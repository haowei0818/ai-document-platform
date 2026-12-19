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
        return file

class DocumentAskSerializer(serializers.Serializer):
    question = serializers.CharField()
