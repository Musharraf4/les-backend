import re
from urllib.parse import urlencode
from users.models import EmailTemplate


def build_email_outreach(company, cfg: dict):
    """
    Builds outreach email using the ACTIVE EmailTemplate from DB.

    All copy (paragraphs etc.) lives in the HTML template.
    Python only injects dynamic values (name, links, etc.)
    and auto-generates a plain-text fallback from the HTML.
    """

    # ---------- Context ----------
    ctx = {
        "target_name": company.target_name or "",
        "website": company.website or "",
        "industry": company.industry or "",
        "contact_name": company.contact_person or "",
        "email": company.email or "",
        "phone": company.phone or "",
        "sender_name": cfg.get("sender_name", "McKinley Acquisition Corp"),
        "sender_company": cfg.get("sender_company", "McKinley Acquisition Corp"),
        "investor_deck": cfg.get("investor_deck_url", ""),  # <<< NEW

    }

    # ---------- Call link construction ----------
    call_link_full = cfg.get("call_link_full")

    def _clean_qs(qs_dict):
        if not qs_dict:
            return ""
        pruned = {k: v for k, v in qs_dict.items() if v}
        return urlencode(pruned)

    if call_link_full:
        call_link = call_link_full
    else:
        call_base = cfg.get("call_link_base", "")
        qs_raw = cfg.get(
            "call_link_qs",
            {
                "name": ctx["target_name"],
                "email": ctx["email"],
                "company": ctx["target_name"],
                "source": "pipeline",
            },
        )
        qs = _clean_qs(qs_raw)
        call_link = f"{call_base}?{qs}" if (call_base and qs) else call_base

    # ---------- Build title for Eleven Labs ----------
    def _build_title(ctx_: dict) -> str:
        company_name = ctx_["target_name"] or ctx_["website"] or "your company"
        sender = ctx_["sender_company"] or "McKinley Acquisition Corp"
        return f"Call for {company_name} on behalf of {sender}"

    def _append_params(url, **params):
        if not url:
            return ""
        sep = "&" if "?" in url else "?"
        return f"{url}{sep}{urlencode({k: v for k, v in params.items() if v is not None})}"

    call_title = _build_title(ctx)

    eleven_link = _append_params(
        call_link,
        intent="start",
        platform="eleven-labs",
        title=call_title,
    )
    vapi_link = _append_params(call_link, intent="start", platform="vapi")

    # ---------- Subject / body (from DB template) ----------
    tpl = EmailTemplate.objects.filter(is_active=True).first()
    if not tpl:
        raise RuntimeError("No active EmailTemplate found in database.")

    subject_template = tpl.subject or ""
    html_template = tpl.body or ""

    # ---------- Replace placeholders in HTML / subject ----------
    replacements = {
        "{{target_name}}": ctx["target_name"],
        "{{eleven_link}}": eleven_link,
        "{{vapi_link}}": vapi_link,
        "{{sender_name}}": ctx["sender_name"],
        "{{call_title}}": call_title,
        "{{subject}}": subject_template,
        "{{investor_deck}}": ctx["investor_deck"],  # <<< NEW
        "{{first_name}}": ctx["contact_name"],  # <<< NEW

    }

    html = html_template
    subject = subject_template

    for k, v in replacements.items():
        html = html.replace(k, v or "")
        subject = subject.replace(k, v or "")

    # ---------- Plain text fallback (auto from HTML, NO copy in code) ----------
    def _html_to_text(html_str: str) -> str:
        if not html_str:
            return ""
        # remove script/style
        text = re.sub(r"(?is)<(script|style).*?>.*?</\1>", "", html_str)
        # block-level line breaks
        text = re.sub(r"(?i)</p\s*>", "\n\n", text)
        text = re.sub(r"(?i)<br\s*/?>", "\n", text)
        # strip all tags
        text = re.sub(r"<[^>]+>", "", text)
        # basic entities
        text = text.replace("&nbsp;", " ").replace("&amp;", "&")
        return text.strip()

    text_plain = _html_to_text(html)

    return subject, html, text_plain

