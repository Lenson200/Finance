import os

from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.utils.deconstruct import deconstructible


@deconstructible
class PrivateProfileStorage(FileSystemStorage):
    def __init__(self):
        super().__init__(location=None, base_url=None)

    @property
    def location(self):
        return os.fspath(settings.PRIVATE_PROFILE_ROOT)

    def url(self, name):
        raise ValueError("Private profile images do not have public URLs.")


private_profile_storage = PrivateProfileStorage()
