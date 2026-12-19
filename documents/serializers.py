from django.conf import settings
from rest_framework import serializers
from .models import Document
from .rag_utils import SUPPORTED_EXTENSIONS, file_extension


class DocumentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Document
        fields = ['id', 'title', 'file', 'uploaded_at', 'status']
        read_only_fields = ['status']

    def validate_file(self, file):
        """上傳當下就擋掉不支援的格式，不要收下之後才變成 failed。"""
        if file_extension(file.name) not in SUPPORTED_EXTENSIONS:
            raise serializers.ValidationError(
                '不支援的檔案格式，只接受 ' + '、'.join(SUPPORTED_EXTENSIONS) + '。'
            )
        limit_mb = settings.MAX_UPLOAD_SIZE_MB
        if file.size > limit_mb * 1024 * 1024:
            raise serializers.ValidationError(f'檔案太大，上限是 {limit_mb} MB。')
        return file

class DocumentAskSerializer(serializers.Serializer):
    question = serializers.CharField()


class AskSourceSerializer(serializers.Serializer):
    document_id = serializers.IntegerField()
    title = serializers.CharField()


class AskAnswerSerializer(serializers.Serializer):
    """問答成功時的回應格式（只用來產生 API 文件）。"""
    answer = serializers.CharField()
    sources = AskSourceSerializer(many=True)


class ErrorSerializer(serializers.Serializer):
    """錯誤回應格式，例如 503：{"code": "llm_unavailable", "detail": "..."}（只用來產生 API 文件）。"""
    code = serializers.CharField()
    detail = serializers.CharField()
