"""H.5: метрика соответствия референсу — синтетические силуэты (без Docker, без Ollama)."""

from PIL import Image, ImageDraw

from agentos.studios.scene.fidelity import color_delta, fidelity, silhouette_iou


def _circle(size=64, center=(32, 32), radius=20, color=(10, 10, 10)):
    image = Image.new("RGB", (size, size), (255, 255, 255))
    ImageDraw.Draw(image).ellipse((center[0] - radius, center[1] - radius,
                                   center[0] + radius, center[1] + radius), fill=color)
    return image


def test_identical_circles_have_iou_one_and_zero_color_delta():
    render = _circle()
    reference = _circle()
    assert silhouette_iou(render, reference) == 1.0
    assert color_delta(render, reference) == 0.0


def test_shifted_circle_lowers_iou_but_keeps_valid_range():
    render = _circle(center=(32, 32))
    reference = _circle(center=(44, 32))
    iou = silhouette_iou(render, reference)
    assert 0.0 < iou < 1.0


def test_disjoint_circles_have_zero_iou_and_no_color_delta():
    render = _circle(size=64, center=(12, 12), radius=8)
    reference = _circle(size=64, center=(52, 52), radius=8)
    assert silhouette_iou(render, reference) == 0.0
    assert color_delta(render, reference) is None


def test_two_blank_white_images_have_iou_one():
    blank = Image.new("RGB", (32, 32), (255, 255, 255))
    assert silhouette_iou(blank, blank) == 1.0
    assert color_delta(blank, blank) is None


def test_different_colored_identical_silhouettes_have_full_iou_and_positive_color_delta():
    render = _circle(color=(10, 10, 10))
    reference = _circle(color=(200, 50, 30))
    assert silhouette_iou(render, reference) == 1.0
    delta = color_delta(render, reference)
    assert delta is not None and delta > 50


def test_fidelity_resizes_reference_to_render_size(tmp_path):
    render = _circle(size=64)
    reference = _circle(size=128, radius=40)
    render_path, reference_path = tmp_path / "render.png", tmp_path / "reference.png"
    render.save(render_path)
    reference.save(reference_path)
    result = fidelity(render_path, reference_path)
    assert set(result) == {"silhouette_iou", "color_delta"}
    assert 0.0 <= result["silhouette_iou"] <= 1.0
