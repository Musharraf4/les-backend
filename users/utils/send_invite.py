# users/email_utils.py
import os
from django.conf import settings
from django.utils.http import urlsafe_base64_encode
from django.utils.encoding import smart_bytes
from django.contrib.auth.tokens import PasswordResetTokenGenerator
from sendgrid import SendGridAPIClient
from sendgrid.helpers.mail import Mail

token_generator = PasswordResetTokenGenerator()

def send_invite_email(user):
    uid = urlsafe_base64_encode(smart_bytes(user.pk))
    token = token_generator.make_token(user)

    accept_url = f"{settings.FRONTEND_INVITE_URL}?uid={uid}&token={token}&email={user.email}"

    subject = "You’re invited – set your password"
    html_content = f"""
        <p>Hello,</p>
        <p>You’ve been invited to join as an analyst. Click the button below to set your password:</p>
        <p><a href="{accept_url}" style="display:inline-block;padding:10px 16px;text-decoration:none;border-radius:6px;background:#1a73e8;color:#fff;">Set Password</a></p>
        <p>Or copy this link:<br>{accept_url}</p>
        <p>This link will expire after it’s used or if a new invite is generated.</p>
    """

    message = Mail(
        from_email=settings.SENDGRID_FROM_EMAIL,
        to_emails=user.email,
        subject=subject,
        html_content=html_content,
    )

    sg = SendGridAPIClient(settings.SENDGRID_API_KEY)
    sg.send(message)

    # Return uid/token if you want to show in API (usually not needed)
    return {"uid": uid, "token": token, "accept_url": accept_url}
