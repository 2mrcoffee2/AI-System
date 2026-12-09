"""Сборка медиа-части панели: PanelMedia из миксинов и один роутер на две студии.

Разбиение P5: общее — `media_common.py`, изображения — `routes_image.py`,
3D — `routes_scene.py`. Здесь только композиция, чтобы оба модуля студий могли
зависеть от общего, а общий — не зависеть от них.
"""

from fastapi import APIRouter

from .media_common import MediaCommon, common_routes
from .routes_image import ImageMedia, image_routes
from .routes_scene import SceneMedia, scene_routes


class PanelMedia(ImageMedia, SceneMedia, MediaCommon):
    """Один объект панели на обе студии: worker.media."""


def media_routes(worker, authorize):
    """Маршруты медиа одним роутером: /images/*, /scene/*, /media/*."""
    routes = APIRouter()
    routes.include_router(image_routes(worker, authorize))
    routes.include_router(scene_routes(worker, authorize))
    routes.include_router(common_routes(worker, authorize))
    return routes
