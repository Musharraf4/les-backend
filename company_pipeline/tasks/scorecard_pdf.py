# company_pipeline/tasks.py
import logging
from celery import shared_task
from django.conf import settings
from django.core.files.base import ContentFile
from django.db import transaction
import logging
import io
from company_pipeline.models.scoring import CompanyCallScore
from company_pipeline.utils.score_email import send_score_email_for_score

import logging
import io
from collections import OrderedDict

from docx import Document
from docx.shared import Pt, Inches, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_ALIGN_VERTICAL
from docx.enum.section import WD_SECTION
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

logger = logging.getLogger(__name__)

# --- category mapping for scorecard sections ---
CATEGORY_MAP = OrderedDict([
    ("Structure", ["Transaction Size", "Capital Required"]),
    ("Fundamentals", ["Growth", "Profitability", "Capital Efficiency"]),
    ("Valuation", ["Relative Value", "Capital Invested"]),
    ("Public Company", ["Worthy", "Ready", "Eager"]),
])


def _safe_slug(text: str) -> str:
    try:
        from slugify import slugify as _slugify
        return _slugify(text or "")
    except Exception:
        return (text or "company").replace(" ", "_")[:40]


def render_scorecard_docx_bytes(score, platform_name: str) -> bytes:
    doc = Document()

    # ----- Base document styling -----
    style = doc.styles["Normal"]
    style.font.name = "Montserrat"
    style.font.size = Pt(8)

    base_section = doc.sections[0]
    base_section.top_margin = Inches(0.4)
    base_section.bottom_margin = Inches(0.4)
    base_section.left_margin = Inches(0.3)
    base_section.right_margin = Inches(0.3)

    # ---------- helpers ----------
    def set_columns(sec, num, space_twips=None):
        sectPr = sec._sectPr
        cols_elems = sectPr.xpath("./w:cols")
        if cols_elems:
            cols = cols_elems[0]
        else:
            cols = OxmlElement("w:cols")
            sectPr.append(cols)
        cols.set(qn("w:num"), str(num))
        if space_twips is not None:
            cols.set(qn("w:space"), str(space_twips))

    def remove_all_borders(table):
        for row in table.rows:
            for cell in row.cells:
                tc = cell._tc
                tcPr = tc.get_or_add_tcPr()
                tcBorders = tcPr.find(qn('w:tcBorders'))
                if tcBorders is not None:
                    tcPr.remove(tcBorders)

    def set_table_width_type(table, width_emu):
        """Set table width with explicit DXA type to prevent Word/PDF from recalculating."""
        tbl = table._tbl
        tblPr = tbl.tblPr
        if tblPr is None:
            tblPr = OxmlElement("w:tblPr")
            tbl.insert(0, tblPr)
        
        # Remove existing width if present
        width_elem = tblPr.find(qn("w:tblW"))
        if width_elem is not None:
            tblPr.remove(width_elem)
        
        # Set new width with DXA type
        width_elem = OxmlElement("w:tblW")
        width_elem.set(qn("w:w"), str(width_emu))
        width_elem.set(qn("w:type"), "dxa")
        tblPr.append(width_elem)

    def set_column_width_type(column, width_emu):
        """Set column width with explicit DXA type."""
        col = column._gridCol
        width_elem = col.find(qn("w:w"))
        if width_elem is None:
            width_elem = OxmlElement("w:w")
            col.append(width_elem)
        width_elem.set(qn("w:w"), str(width_emu))
        width_elem.set(qn("w:type"), "dxa")

    def set_cell_padding(cell, top=None, bottom=None, left=None, right=None):
        tc = cell._tc
        tcPr = tc.get_or_add_tcPr()
        tcMar = tcPr.find(qn('w:tcMar'))
        if tcMar is None:
            tcMar = OxmlElement('w:tcMar')
            tcPr.append(tcMar)

        if top is not None:
            top_elem = tcMar.find(qn('w:top'))
            if top_elem is None:
                top_elem = OxmlElement('w:top')
                tcMar.append(top_elem)
            top_elem.set(qn('w:w'), str(top))
            top_elem.set(qn('w:type'), 'dxa')

        if bottom is not None:
            bottom_elem = tcMar.find(qn('w:bottom'))
            if bottom_elem is None:
                bottom_elem = OxmlElement('w:bottom')
                tcMar.append(bottom_elem)
            bottom_elem.set(qn('w:w'), str(bottom))
            bottom_elem.set(qn('w:type'), 'dxa')

        if left is not None:
            left_elem = tcMar.find(qn('w:left'))
            if left_elem is None:
                left_elem = OxmlElement('w:left')
                tcMar.append(left_elem)
            left_elem.set(qn('w:w'), str(left))
            left_elem.set(qn('w:type'), 'dxa')

        if right is not None:
            right_elem = tcMar.find(qn('w:right'))
            if right_elem is None:
                right_elem = OxmlElement('w:right')
                tcMar.append(right_elem)
            right_elem.set(qn('w:w'), str(right))
            right_elem.set(qn('w:type'), 'dxa')

    def enable_cell_text_wrap(cell):
        """Enable text wrapping in a cell by removing noWrap property."""
        tc_pr = cell._tc.get_or_add_tcPr()
        no_wrap = tc_pr.find(qn("w:noWrap"))
        if no_wrap is not None:
            tc_pr.remove(no_wrap)

    def set_cell_borders(cell, color="D3D3D3", size=8):
        tc_pr = cell._tc.get_or_add_tcPr()
        borders = tc_pr.find(qn("w:tcBorders"))
        if borders is None:
            borders = OxmlElement("w:tcBorders")
            tc_pr.append(borders)

        for edge in ("top", "left", "bottom", "right"):
            tag = qn("w:" + edge)
            elem = borders.find(tag)
            if elem is None:
                elem = OxmlElement("w:" + edge)
                borders.append(elem)
            elem.set(qn("w:val"), "single")
            elem.set(qn("w:sz"), str(size))
            elem.set(qn("w:color"), color)

    def title_paragraph(text: str):
        p = doc.add_paragraph()
        r = p.add_run(text.upper())
        r.bold = True
        r.font.size = Pt(8)
        r.font.name = "Montserrat"
        p.paragraph_format.space_before = Pt(2)
        p.paragraph_format.space_after = Pt(1)
        return p

    def shade_cell(cell, color_hex: str):
        tc_pr = cell._tc.get_or_add_tcPr()
        shd = tc_pr.find(qn("w:shd"))
        if shd is None:
            shd = OxmlElement("w:shd")
            tc_pr.append(shd)
        shd.set(qn("w:val"), "clear")
        shd.set(qn("w:color"), "auto")
        shd.set(qn("w:fill"), color_hex)

    def style_score_row(row, bold=False, left_align_first_col=False):
        """
        Smaller scorecard rows: 7pt font, tight padding.
        """
        for col_idx, cell in enumerate(row.cells):
            set_cell_padding(cell, top=1, bottom=1, left=60, right=60)
            set_cell_borders(cell)
            enable_cell_text_wrap(cell)
            cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            for p in cell.paragraphs:
                if left_align_first_col and col_idx == 0:
                    p.alignment = WD_ALIGN_PARAGRAPH.LEFT
                else:
                    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                p.paragraph_format.space_before = Pt(0)
                p.paragraph_format.space_after = Pt(0)
                p.paragraph_format.widow_control = True
                for r in p.runs:
                    r.bold = bold
                    r.font.size = Pt(7)  # smaller than body
                    r.font.name = "Montserrat"

    def set_global_footer(doc_obj, text: str):
        for sec in doc_obj.sections:
            footer = sec.footer
            if footer.paragraphs:
                p = footer.paragraphs[0]
                p.text = ""
            else:
                p = footer.add_paragraph()
            p.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.space_before = Pt(0)
            r = p.add_run(text)
            r.font.size = Pt(8)
            r.font.name = "Montserrat"

    # ---------- extracted content ----------
    extracted = getattr(score, "extracted", {}) or {}
    cim_fields = (extracted.get("cim_fields") or {})
    big_idea = (cim_fields.get("big_idea_and_business_model") or {})
    business_desc = (
        big_idea.get("business_description")
        or "Enterprise Generative AI Platform"
    )

    business_overview = extracted.get("business_overview", "")
    investment_outlook = extracted.get("investment_outlook", "")
    investment_thesis = extracted.get("investment_thesis", "")
    competitive_diff = extracted.get("competitive_differentiation", "")
    valuation_implication = extracted.get("valuation_implication", "")
    current_metrics = extracted.get("current_metrics", "")
    comparable_analysis = extracted.get("comparable_analysis", "")
    leadership_experience = extracted.get("leadership_experience", "")
    investment_risks = extracted.get("investment_risks", "")

    coverage = score.coverage_0to1 if score.coverage_0to1 is not None else 1.0
    metrics = getattr(score, "metrics", {}) or {}
    total_weight_pct = 0.0
    for m in metrics.values():
        if isinstance(m, dict):
            total_weight_pct += float(m.get("weight_pct") or 0.0)
    if not total_weight_pct:
        total_weight_pct = 1.0
    TARGET_TOTAL = getattr(score, "weights_sum", 30.0) or 30.0

    # ==========================================================
    # 1) FIRST SECTION: REAL 2 COLUMNS (header + narrative + scorecard)
    # ==========================================================
    column_gap_twips = 260
    set_columns(base_section, num=2, space_twips=column_gap_twips)

    page_width = base_section.page_width
    content_width = page_width - base_section.left_margin - base_section.right_margin
    gap_emu = int(column_gap_twips / 1440 * 914400)
    col_width_emu = (content_width - gap_emu) // 2

    # ---- Header, aligned to left column width ----
    header_table = doc.add_table(rows=2, cols=2)
    header_table.autofit = False
    header_table.alignment = WD_TABLE_ALIGNMENT.LEFT
    
    # Use very conservative width (80% of column) to prevent overlap with second column
    # PDF export can be unpredictable, so we need extra margin
    # Use 80% of column width to ensure header table stays well within left column
    safe_header_width = int(col_width_emu * 0.98)
    
    # Set table width with explicit type for PDF compatibility - use safe width
    set_table_width_type(header_table, safe_header_width)
    header_table.preferred_width = safe_header_width

    # Calculate column widths within the safe table width
    # Padding is internal to cells: 40 dxa left + 40 dxa right = 80 dxa per cell
    # For 2 cells: 160 dxa total internal padding
    internal_padding = 160  # Total padding for both cells (left+right)
    available_for_columns = safe_header_width - internal_padding
    
    name_width = int(available_for_columns * 0.76)
    score_width = available_for_columns - name_width
    
    header_table.columns[0].width = name_width
    header_table.columns[1].width = score_width
    set_column_width_type(header_table.columns[0], name_width)
    set_column_width_type(header_table.columns[1], score_width)
    
    # Enable text wrapping and set padding for header cells
    # Use smaller padding (40 dxa instead of 60) to ensure table fits better
    for row in header_table.rows:
        for cell in row.cells:
            set_cell_padding(cell, top=1, bottom=1, left=40, right=40)
            enable_cell_text_wrap(cell)

    name_cell = header_table.rows[0].cells[0]
    score_cell = header_table.rows[0].cells[1]

    p_name = name_cell.paragraphs[0]
    p_name.paragraph_format.space_before = Pt(0)
    p_name.paragraph_format.space_after = Pt(0)
    r_name = p_name.add_run(score.company.target_name or score.company.name or "")
    r_name.bold = True
    r_name.font.size = Pt(12)
    r_name.font.name = "Montserrat"

    p_score = score_cell.paragraphs[0]
    p_score.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    p_score.paragraph_format.space_before = Pt(0)
    p_score.paragraph_format.space_after = Pt(0)
    r_score = p_score.add_run(f"{score.score_quality_0to1:.2f} / {coverage:.2f}")
    r_score.bold = True
    r_score.font.size = Pt(10)
    r_score.font.name = "Montserrat"

    subtitle_cell = header_table.rows[1].cells[0]
    mkly_cell = header_table.rows[1].cells[1]

    p_sub = subtitle_cell.paragraphs[0]
    p_sub.paragraph_format.space_before = Pt(0)
    p_sub.paragraph_format.space_after = Pt(4)
    r_sub = p_sub.add_run(business_desc or "")
    r_sub.italic = True
    r_sub.font.size = Pt(9)
    r_sub.font.name = "Montserrat"

    p_mkly = mkly_cell.paragraphs[0]
    p_mkly.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_mkly.paragraph_format.space_before = Pt(0)
    p_mkly.paragraph_format.space_after = Pt(4)
    r_mkly = p_mkly.add_run("MKLY Score")
    r_mkly.font.size = Pt(6)
    r_mkly.font.name = "Montserrat"

    remove_all_borders(header_table)
    doc.add_paragraph("")

    # ---- Narrative blocks (2-column) ----
    def add_block(title: str, text: str):
        if not text:
            return
        title_paragraph(title)
        p = doc.add_paragraph(text)
        p.paragraph_format.space_after = Pt(4)
        p.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        p.paragraph_format.widow_control = True

    add_block("Business Overview", business_overview)
    add_block("Investment Outlook", investment_outlook)
    add_block("Investment Thesis", investment_thesis)
    add_block("Competitive Differentiation", competitive_diff)
    add_block("Valuation Implication", valuation_implication)
    add_block("Current Metrics", current_metrics)
    add_block("Comparable Analysis", comparable_analysis)
    add_block("Leadership & Proven Experience", leadership_experience)
    add_block("Investment Risks Snapshot", investment_risks)

    # ---- Scorecard (still in this 2-column section, but smaller) ----
    title_paragraph("Scorecard")

    header_gray = "D9D9D9"

    metrics_table = doc.add_table(rows=1, cols=2)
    metrics_table.autofit = False

    # ---- FORCE alignment with left edge of column ----
    metrics_table.alignment = WD_TABLE_ALIGNMENT.LEFT

    # ---- Calculate safe table width for PDF export ----
    # Account for cell padding: 60 dxa left + 60 dxa right = 120 dxa per cell
    # For 2 cells: 120 * 2 = 240 dxa total padding
    # Account for borders: ~11 dxa per border, 3 internal borders = ~33 dxa
    # Use 80% of available width to ensure PDF export doesn't overflow
    padding_width_emu = 250  # Total left+right padding for both cells
    border_width_emu = 33   # Internal borders
    safe_col_width = col_width_emu - padding_width_emu - border_width_emu
    table_width = int(safe_col_width * 0.80)  # Conservative 80% to prevent PDF overflow
    
    # Set table width with explicit DXA type for PDF compatibility
    set_table_width_type(metrics_table, table_width)
    metrics_table.preferred_width = table_width

    # ---- Column distribution inside smaller table ----
    m_name_width = int(table_width * 0.65)  # Slightly wider for metric names
    m_score_width = table_width - m_name_width

    metrics_table.columns[0].width = m_name_width
    metrics_table.columns[1].width = m_score_width
    set_column_width_type(metrics_table.columns[0], m_name_width)
    set_column_width_type(metrics_table.columns[1], m_score_width)

    hdr_row = metrics_table.rows[0]
    hdr_cells = hdr_row.cells
    hdr_cells[0].text = "Metric"
    hdr_cells[1].text = "Score"
    for cell in hdr_cells:
        shade_cell(cell, header_gray)
        set_cell_padding(cell, top=1, bottom=1, left=60, right=60)
        set_cell_borders(cell)
        enable_cell_text_wrap(cell)
        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        for p in cell.paragraphs:
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(0)
            p.paragraph_format.widow_control = True
            for r in p.runs:
                r.bold = True
                r.font.size = Pt(7)
                r.font.name = "Montserrat"

    for category, metric_names in CATEGORY_MAP.items():
        cat_contrib = 0.0
        for name in metric_names:
            m = metrics.get(name)
            if not m:
                continue

            contrib = None
            if isinstance(m, dict):
                contrib = m.get("contrib_0to30")
            else:
                contrib = getattr(m, "contrib_0to30", None)

            if contrib is None:
                if isinstance(m, dict):
                    s13 = float(m.get("score_1to3") or 0.0)
                    w = float(m.get("weight_pct") or 0.0)
                else:
                    s13 = float(getattr(m, "score_1to3", 0.0) or 0.0)
                    w = float(getattr(m, "weight_pct", 0.0) or 0.0)
                if w > 0:
                    share = w / total_weight_pct
                    w30 = share * TARGET_TOTAL
                    contrib = (s13 / 3.0) * w30
                else:
                    contrib = 0.0
            cat_contrib += float(contrib or 0.0)

        cat_score = cat_contrib / TARGET_TOTAL if TARGET_TOTAL else 0.0

        cat_row = metrics_table.add_row()
        cat_cells = cat_row.cells
        cat_cells[0].text = category
        cat_cells[1].text = f"{cat_score:.2f}"
        style_score_row(cat_row, bold=True, left_align_first_col=True)

        for name in metric_names:
            m = metrics.get(name)
            if not m:
                continue
            score_1to3 = (
                m.get("score_1to3", "")
                if isinstance(m, dict)
                else getattr(m, "score_1to3", "")
            )
            row = metrics_table.add_row()
            row_cells = row.cells
            row_cells[0].text = str(name)
            row_cells[1].text = str(score_1to3)
            style_score_row(row, bold=False, left_align_first_col=True)

    comp_row = metrics_table.add_row()
    comp_cells = comp_row.cells
    comp_cells[0].text = "Composite Score"
    comp_cells[1].text = f"{score.score_quality_0to1:.2f}"
    for cell in comp_cells:
        shade_cell(cell, header_gray)
        set_cell_padding(cell, top=2, bottom=2, left=60, right=60)
        set_cell_borders(cell)
        enable_cell_text_wrap(cell)
        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        for p in cell.paragraphs:
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(0)
            p.paragraph_format.widow_control = True
            for r in p.runs:
                r.bold = True
                r.font.size = Pt(7)
                r.font.name = "Montserrat"

    # ==========================================================
    # 2) POTENTIAL DEAL – full-width section AFTER scorecard
    # ==========================================================
    deal_section = doc.add_section(WD_SECTION.CONTINUOUS)
    deal_section.top_margin = base_section.top_margin
    deal_section.bottom_margin = base_section.bottom_margin
    deal_section.left_margin = base_section.left_margin
    deal_section.right_margin = base_section.right_margin
    set_columns(deal_section, num=1)

    doc.add_paragraph("")
    doc.add_paragraph("")

    deal_bg = "F2F2F2"
    deal_wrapper = doc.add_table(rows=1, cols=1)
    deal_wrapper.autofit = False
    deal_wrapper.alignment = WD_TABLE_ALIGNMENT.LEFT

    full_width_emu = (
        deal_section.page_width
        - deal_section.left_margin
        - deal_section.right_margin
    )
    deal_wrapper.preferred_width = full_width_emu

    deal_cell = deal_wrapper.rows[0].cells[0]
    remove_all_borders(deal_wrapper)
    shade_cell(deal_cell, deal_bg)

    p_title = deal_cell.add_paragraph()
    p_title.paragraph_format.space_after = Pt(4)
    p_title.paragraph_format.keep_with_next = True
    r_title = p_title.add_run("The Potential Deal That Got Our Attention".upper())
    r_title.bold = True
    r_title.font.size = Pt(8)
    r_title.font.name = "Montserrat"
    r_title.font.color.rgb = RGBColor(0x1B, 0x7A, 0x46)

    deal_p = deal_cell.add_paragraph()
    deal_p.paragraph_format.space_after = Pt(1)
    deal_p.paragraph_format.keep_with_next = True

    r = deal_p.add_run(
        "TecnoFast ambitions — scaling modular construction across globally through "
        "strategic acquisitions, capacity expansion, and platform investments — align "
        "with McKinley’s purpose-built mandate.\n\n"
    )
    r.bold = True
    r.font.size = Pt(8)
    r.font.name = "Montserrat"

    r = deal_p.add_run(
        "Potential SPAC Transaction — ~$960Mn Enterprise Value (8x EBITDA)\n"
    )
    r.bold = True
    r.font.size = Pt(8)
    r.font.name = "Montserrat"

    r = deal_p.add_run(
        "Cash at Close: $400M → $100Mn PIPE/Trust + $300Mn Debt\n"
        "$340M buy-out Owner / $50Mn to balance sheet / $10M Deal Expense\n\n"
    )
    r.font.size = Pt(8)
    r.font.name = "Montserrat"

    bullets = [
        "McKinley SPAC merges with TecnoFast",
        "McKinley (with new investors) earn ~30% ownership",
        "Investor1 (Current 60%) receives $340M cash + 1×2026 EBITDA earn-out 3 years + 15% equity roll over",
        "Investor2 (Current 40%) increases ownership to ~54% with no new investment; earn-out obligation applies",
    ]
    for text in bullets:
        p = deal_cell.add_paragraph(style="List Bullet")
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(1)
        p.paragraph_format.keep_together = True
        r = p.add_run(text)
        r.font.size = Pt(8)
        r.font.name = "Montserrat"

    # ==========================================================
    # 3) FOOTER
    # ==========================================================
    set_global_footer(
        doc,
        f"{platform_name} — Confidential. For diligence and evaluation only."
    )

    buf = io.BytesIO()
    doc.save(buf)
    buf.seek(0)
    return buf.getvalue()




@shared_task(bind=True, max_retries=3, default_retry_delay=20)
def generate_company_score_pdf(self, score_id: str):
    try:
        score = (
            CompanyCallScore.objects
            .select_related(
                "company",
                "pipeline_item__pipeline",
                "pipeline_item__current_stage",
                "pipeline_item__current_step",
            )
            .get(pk=score_id)
        )
    except CompanyCallScore.DoesNotExist:
        logger.warning("CompanyCallScore %s not found; skipping PDF", score_id)
        return

    try:
        platform_name = getattr(settings, "PLATFORM_NAME", "McKinelyCorp")
        # pdf_bytes = render_scorecard_pdf_bytes(score, platform_name=platform_name)
        docx_bytes = render_scorecard_docx_bytes(score, platform_name=platform_name)

        company_label = score.company.target_name or score.company.name or "company"
        filename = f"scorecard-{_safe_slug(company_label)}.docx"

        content = ContentFile(docx_bytes)

        with transaction.atomic():
            score.refresh_from_db()
            score.pdf_url.save(filename, content, save=False)
            score.save(update_fields=["pdf_url"])

        try:
            item = score.pipeline_item
            if item:
                cur_tpl = item.current_stage.template if item.current_stage else None
                next_code = getattr(cur_tpl, "next_code", None)

                if cur_tpl and cur_tpl.code == "ai_call_initiated" and next_code:
                    item.transition_to_codes(
                        to_stage_code=next_code,
                        note="Auto via PDF ready: call fully analyzed",
                    )
                elif cur_tpl and cur_tpl.code == "ai_call_initiated":
                    item.transition_to_codes(
                        to_stage_code="ai_analysis",
                        note="Auto via PDF ready: call fully analyzed",
                    )
        except Exception:
            logger.exception(
                "Stage advance after PDF ready failed for CompanyCallScore %s",
                score_id,
            )

        try:
            send_score_email_for_score(score)
        except Exception:
            logger.exception(
                "Sending score email failed for CompanyCallScore %s",
                score_id,
            )

        logger.info("Score PDF attached to CompanyCallScore %s as %s", score_id, filename)
    except Exception as exc:
        logger.exception("PDF generation failed for CompanyCallScore %s", score_id)
        raise self.retry(exc=exc)
