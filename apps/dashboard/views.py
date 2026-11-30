from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .services import build_dashboard


class DashboardView(APIView):
    """GET /api/v1/dashboard/ — role-scoped counts and at most ten action rows."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(build_dashboard(request))
