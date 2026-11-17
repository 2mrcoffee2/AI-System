"""Ограниченное декодирование PNG/JPEG для локальных загрузок панели."""

from io import BytesIO

from PIL import Image

MAX_UPLOAD = 2_000_000
MAX_PIXELS = 8_000_000
BITMAP_TYPES = {"PNG": "image/png", "JPEG": "image/jpeg"}


def decode_bitmap(data: bytes, mime: str, *, max_bytes: int = MAX_UPLOAD) -> bytes:
    """Проверить формат и вернуть новый PNG без метаданных исходника."""
    if mime not in BITMAP_TYPES.values():
        raise ValueError("Выберите PNG или JPEG")
    if len(data) > max_bytes:
        raise ValueError("Изображение превышает установленный лимит байтов")
    with Image.open(BytesIO(data), formats=list(BITMAP_TYPES)) as image:
        if BITMAP_TYPES.get(image.format) != mime:
            raise ValueError("Тип файла не совпадает с содержимым PNG/JPEG")
        if image.width * image.height > MAX_PIXELS or getattr(image, "n_frames", 1) != 1:
            raise ValueError("Допустим один кадр размером до 8 мегапикселей")
        image.load()
        clean = image.convert("RGBA")
        clean.info.clear()
        output = BytesIO()
        clean.save(output, format="PNG")
        if output.tell() > max_bytes:
            raise ValueError("Изображение после декодирования превышает лимит байтов")
        return output.getvalue()
