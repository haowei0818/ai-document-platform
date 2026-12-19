from django.conf import settings
from django.views.generic import TemplateView


class IndexView(TemplateView):
    """操作介面的入口。頁面本身不需要登入，登入狀態由前端用 JWT 自己管理。"""
    template_name = 'frontend/index.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['demo_mode'] = settings.LLM_BACKEND == 'fake'
        return context
