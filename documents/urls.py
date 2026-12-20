from django.urls import path
from . import views

urlpatterns = [
    path('upload/', views.DocumentUploadView.as_view(), name='document-upload'),
    path('', views.DocumentListView.as_view(), name='document-list'),
    path('<int:pk>/', views.DocumentDetailView.as_view(), name='document-delete'),
    path('<int:pk>/reprocess/', views.DocumentReprocessView.as_view(), name='document-reprocess'),
    path('ask/', views.DocumentAskView.as_view(), name='document-ask'),
    path('ask/stream/', views.DocumentAskStreamView.as_view(), name='document-ask-stream'),
]
