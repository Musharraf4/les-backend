from django.urls import path
from .views import FileUploadView, FileListView, FilePreviewView, ParseCompaniesPreviewView, RevalidateCompaniesView, \
    DeleteFileView
from .views import ExtractCompanyDataView

from rest_framework.routers import DefaultRouter
from users.views.company_attachment import CompanyNoteViewSet, CompanyAttachmentViewSet, CompanyViewSet, \
    EmailTemplateViewSet
from .views.audit import GlobalHistoryEntryViewSet
from .views.invite_user import InviteCreateView, AcceptInviteView
from .views.user_view import AnalystUserView

router = DefaultRouter()
router.register(r"company-notes", CompanyNoteViewSet, basename="company-notes")
router.register(r"company-attachments", CompanyAttachmentViewSet, basename="company-attachments")
router.register(r"companies", CompanyViewSet, basename="company")
router.register("email-template", EmailTemplateViewSet, basename="email_template")
router.register(r"history", GlobalHistoryEntryViewSet, basename="global-history")




urlpatterns = [
    # user/
    path("invite/", InviteCreateView.as_view(), name="invite-create"),
    path("accept-invite/", AcceptInviteView.as_view(), name="accept-invite"),
    path("file/upload/", FileUploadView.as_view(), name="file-upload"),
    path("file/list/", FileListView.as_view(), name="file-list"),
    path('file/read/', ParseCompaniesPreviewView.as_view(), name='file-preview'),
    path('file/delete/', DeleteFileView.as_view(), name='file-delete'),
    path("file/preview/<uuid:pk>/", FilePreviewView.as_view(), name="file-preview"),
    path("file/extract/<uuid:pk>/", ExtractCompanyDataView.as_view(), name="file-extract"),
    path("file/revalidate/", RevalidateCompaniesView.as_view(), name="file-revalidate"),
    path("analyst/", AnalystUserView.as_view(), name="analyst-list-delete"),

              ] + router.urls
