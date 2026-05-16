# company_pipeline/utils/retry_email.py
from __future__ import annotations

import base64

from django.conf import settings
from django.utils import timezone

from company_pipeline.models import PipelineItem
from company_pipeline.models.ai_calling import AiCallLink
from company_pipeline.models.quota import GlobalConfig
from company_pipeline.utils.email import build_email_outreach
from company_pipeline.utils.ai_calling import build_tracking_absolute
from company_pipeline.integrations.sendgrid import schedule_single
from company_pipeline.models.scoring import CompanyCallScore, CompanyScoreLink



def send_retry_email_for_item_with_link(item: PipelineItem, link: AiCallLink) -> bool:
    """
    Send the outreach email immediately for a single PipelineItem,
    reusing the SAME AiCallLink.
    Returns True if SendGrid accepted the send (sg_message_id is not None).
    """
    if not item or not item.company or not item.company.email:
        return False

    gc = GlobalConfig.objects.first()
    global_attachment = gc.email_outreach_attachment if gc and gc.email_outreach_attachment else None

    sg_attachment = None
    investor_deck_url = ""
    if global_attachment:
        content_bytes = global_attachment.read()
        sg_attachment = {
            "content": base64.b64encode(content_bytes).decode("utf-8"),
            "type": "application/octet-stream",  # or "application/pdf" if you know it
            "filename": global_attachment.name.split("/")[-1],
            "disposition": "attachment",
        }
        investor_deck_url = getattr(global_attachment, "url", "") or ""

    tracking_url = build_tracking_absolute(link)

    cfg_local = (item.current_stage.config or {}).copy() if item.current_stage else {}
    cfg_local["call_link_base"] = tracking_url
    cfg_local["call_link_qs"] = {}
    cfg_local["investor_deck_url"] = investor_deck_url

    subject, html, text = build_email_outreach(item.company, cfg_local)

    sg_message_id = schedule_single(
        to_email=item.company.email,
        from_email=settings.SENDGRID_FROM_EMAIL,
        subject=subject,
        html=html,
        text=text,
        batch_id=None,
        send_at_unix=None,
        custom_args={
            "pipeline_item_id": str(item.id),
            "retry_reason": "ai_call_failed_resend_same_link",
        },
        attachments=[sg_attachment] if sg_attachment else None,
    )

    if sg_message_id:
        PipelineItem.objects.filter(pk=item.pk).update(sg_message_id=sg_message_id)
        return True
    return False


def _get_score_file_url(score: CompanyCallScore) -> str:
    """
    Get URL of generated scorecard file (pdf_url actually holds your DOCX on S3).
    """
    f = score.pdf_url
    if f:
        return getattr(f, "url", "") or ""
    return ""


def send_score_email_for_score(score: CompanyCallScore) -> bool:
    """
    Create (or reuse) a CompanyScoreLink for this score and send an email
    with a backend tracking URL that will redirect to the frontend with
    target_name + file_url in query params.
    """
    item = score.pipeline_item
    company = score.company

    if not company or not company.email:
        return False

    file_url = _get_score_file_url(score)

    # Create or reuse link
    link, _ = CompanyScoreLink.objects.get_or_create(
        score=score,
        defaults={
            "pipeline_item": item,
            "company": company,
            "file_url": file_url,
        },
    )

    # Backend tracking URL (must be absolute in email)
    base = getattr(
        settings,
        "SCORE_TRACKING_BASE_URL",
        "https://introact.grayphite.com/company/score/track",
    )
    tracking_url = f"{base.rstrip('/')}/{link.token}/"

    subject = f"Your MAC Scorecard – {company.target_name}"

    # Simple, email-friendly “card” layout + button
    html = f"""\
<!doctype html>
<html>
  <head>
    <meta charset="utf-8" />
    <title>{subject}</title>
  </head>
  <body style="margin:0;padding:0;background-color:#f3f4f6;font-family:Arial,Helvetica,sans-serif;">
    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="background-color:#f3f4f6;padding:24px 0;">
      <tr>
        <td align="center">
          <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="max-width:600px;background-color:#ffffff;border-radius:8px;overflow:hidden;border:1px solid #e5e7eb;">
            <tr>
              <td style="padding:24px 24px 16px 24px;background-color:#111827;">
                <h1 style="margin:0;font-size:20px;line-height:1.4;color:#f9fafb;font-weight:600;">
                  MAC Scorecard Ready
                </h1>
                <p style="margin:4px 0 0 0;font-size:13px;color:#9ca3af;">
                  Target: {company.target_name}
                </p>
              </td>
            </tr>

            <tr>
              <td style="padding:24px;">
                <p style="margin:0 0 12px 0;font-size:14px;color:#111827;">
                  Hello,
                </p>

                <p style="margin:0 0 12px 0;font-size:14px;color:#4b5563;">
                  Your MAC scorecard for <strong>{company.target_name}</strong> is now available.
                </p>

                <p style="margin:0 0 16px 0;font-size:14px;color:#4b5563;">
                  Click the button below to view or download the full scorecard, including key diligence
                  metrics, call insights and the overall score.
                </p>

                <table role="presentation" cellspacing="0" cellpadding="0" border="0" style="margin:16px 0 24px 0;">
                  <tr>
                    <td align="center">
                      <a href="{tracking_url}"
                         style="display:inline-block;padding:10px 20px;border-radius:999px;
                                background-color:#2563eb;color:#ffffff;text-decoration:none;
                                font-size:14px;font-weight:600;">
                        View your scorecard
                      </a>
                    </td>
                  </tr>
                </table>

                <p style="margin:0 0 8px 0;font-size:12px;color:#6b7280;">
                  If the button doesn’t work, copy and paste this link into your browser:
                </p>
                <p style="margin:0 0 16px 0;font-size:12px;color:#2563eb;word-break:break-all;">
                  <a href="{tracking_url}" style="color:#2563eb;text-decoration:underline;">
                    {tracking_url}
                  </a>
                </p>

                <p style="margin:0;font-size:12px;color:#9ca3af;">
                  This scorecard was generated based on your recent MAC diligence call.
                </p>
              </td>
            </tr>

            <tr>
              <td style="padding:16px 24px;background-color:#f9fafb;border-top:1px solid #e5e7eb;">
                <p style="margin:0;font-size:11px;color:#9ca3af;line-height:1.5;">
                  © {timezone.now().year} McKinley Acquisition Corp. All rights reserved.
                </p>
              </td>
            </tr>
          </table>
        </td>
      </tr>
    </table>
  </body>
</html>
"""

    text = (
        f"Your MAC scorecard for {company.target_name} is ready.\n\n"
        f"View your scorecard: {tracking_url}\n\n"
        "If the link doesn’t open when you click it, copy and paste it into your browser."
    )

    sg_message_id = schedule_single(
        to_email=company.email,
        from_email=settings.SENDGRID_FROM_EMAIL,
        subject=subject,
        html=html,
        text=text,
        batch_id=None,
        send_at_unix=None,  # send now
        custom_args={
            "pipeline_item_id": str(item.id) if item else "",
            "score_id": str(score.id),
            "reason": "company_score_ready",
        },
    )

    return bool(sg_message_id)
