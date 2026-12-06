"""Tencent COS operations for direct browser multipart uploads."""

from urllib.parse import quote

from flask import current_app, g
from werkzeug.exceptions import BadGateway, Conflict, ServiceUnavailable


class UploadMissing(Conflict):
    description = "COS 分片会话已结束，请检查上传结果。"


class COSStorage:
    def __init__(self, config):
        from qcloud_cos import CosConfig, CosS3Client
        from qcloud_cos.cos_exception import CosClientError, CosServiceError

        self.bucket = config["COS_BUCKET"]
        self.client = CosS3Client(CosConfig(
            Region=config["COS_REGION"],
            SecretId=config["COS_SECRET_ID"],
            SecretKey=config["COS_SECRET_KEY"],
            Scheme="https",
        ))
        self.client_error = CosClientError
        self.service_error = CosServiceError

    def _request(self, operation, *, missing_upload=False, missing_object=False, **params):
        try:
            return operation(Bucket=self.bucket, **params)
        except self.service_error as error:
            status = error.get_status_code()
            code = error.get_error_code()
            if missing_upload and code == "NoSuchUpload":
                raise UploadMissing() from error
            if missing_object and status == 404 and code != "NoSuchBucket":
                return None
            current_app.logger.warning("COS %s failed (%s, %s)", operation.__name__, status, code)
            raise BadGateway("COS 请求失败，请重试。") from error
        except self.client_error as error:
            current_app.logger.warning("COS %s could not reach storage", operation.__name__)
            raise BadGateway("无法连接 COS，请重试。") from error

    def create(self, key, session_id, sha256):
        response = self._request(
            self.client.create_multipart_upload, Key=key, ContentType="application/octet-stream",
            Metadata={"x-cos-meta-omniplan-session": session_id, "x-cos-meta-omniplan-sha256": sha256},
        )
        return response["UploadId"]

    def list_parts(self, key, upload_id):
        parts = []
        marker = 0
        while True:
            response = self._request(
                self.client.list_parts, Key=key, UploadId=upload_id, PartNumberMarker=marker,
                missing_upload=True,
            )
            parts.extend({
                "number": int(part["PartNumber"]), "size": int(part["Size"]), "etag": part["ETag"],
            } for part in response.get("Part", []))
            if str(response.get("IsTruncated", "false")).lower() != "true":
                return parts
            next_marker = int(response["NextPartNumberMarker"])
            if next_marker <= marker:
                raise BadGateway("COS 返回的分片列表无效。")
            marker = next_marker

    def sign_part(self, key, upload_id, number):
        return self._request(
            self.client.get_presigned_url, Key=key, Method="PUT", Expired=900,
            Params={"uploadId": upload_id, "partNumber": number},
        )

    def complete(self, key, upload_id, parts):
        return self._request(
            self.client.complete_multipart_upload, Key=key, UploadId=upload_id, missing_upload=True,
            MultipartUpload={"Part": [
                {"PartNumber": part["number"], "ETag": part["etag"]} for part in parts
            ]},
        )

    def head(self, key):
        response = self._request(self.client.head_object, Key=key, missing_object=True)
        if response is None:
            return None
        headers = {name.lower(): value for name, value in response.items()}
        return {
            "size": int(headers["content-length"]),
            "session_id": headers.get("x-cos-meta-omniplan-session"),
            "sha256": headers.get("x-cos-meta-omniplan-sha256"),
        }

    def abort(self, key, upload_id):
        try:
            self._request(self.client.abort_multipart_upload, Key=key, UploadId=upload_id, missing_upload=True)
        except UploadMissing:
            pass

    def download(self, key, filename):
        return self._request(
            self.client.get_presigned_download_url, Key=key, Expired=300,
            Params={"response-content-disposition": "attachment; filename*=UTF-8''" + quote(filename, safe="")},
        )

    def delete(self, key):
        self._request(self.client.delete_object, Key=key, missing_object=True)


def storage():
    instance = current_app.config.get("COS_STORAGE")
    if instance is not None:
        return instance
    if "cos_storage" not in g:
        config = current_app.config
        if not all(config.get(key) for key in ("COS_BUCKET", "COS_REGION", "COS_SECRET_ID", "COS_SECRET_KEY")):
            raise ServiceUnavailable("COS 尚未配置，文件上传和下载暂不可用。")
        g.cos_storage = COSStorage(config)
    return g.cos_storage
