"""
URL configuration for introact_backend project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path, include, re_path
from drf_yasg.views import get_schema_view
from rest_framework import permissions
from rest_framework_simplejwt.views import TokenRefreshView

from drf_yasg import openapi

from users.views import CustomTokenObtainPairView
from django.http import HttpResponse

openapi_info = openapi.Info(
    title="Intro Act",
    default_version="v1",
    description="Internal APIs for Intro Act.",
    terms_of_service="https://example.com/terms/",
    contact=openapi.Contact(email="support@grayphite.com"),
    license=openapi.License(name="Proprietary"),
    consumes=["multipart/form-data", "application/json"]
)

schema_view = get_schema_view(
    openapi_info,
    public=True,  # docs visible without auth; set False if you want auth-gated docs
    permission_classes=(permissions.AllowAny,),  # lock down in prod if needed
)

urlpatterns = [
    re_path(r"^api/docs(?P<format>\.json|\.yaml)$", schema_view.without_ui(cache_timeout=0), name="schema-json"),
    path("api/docs/", schema_view.with_ui("swagger", cache_timeout=0), name="schema-swagger-ui"),
    path("api/redoc/", schema_view.with_ui("redoc", cache_timeout=0), name="schema-redoc"),
    path("api-auth/", include(("rest_framework.urls", "rest_framework"), namespace="rest_framework")),
    path("healthz/", lambda r: HttpResponse("ok")),
    path('admin/', admin.site.urls),
    path("ckeditor5/", include("django_ckeditor_5.urls")),

    path('api/token/', CustomTokenObtainPairView.as_view(), name='token_obtain_pair'),
    path('api/token/refresh/', TokenRefreshView.as_view(), name='token_refresh'),
    path('user/', include('users.urls')),
    path('company/', include('company_pipeline.urls'))
]
