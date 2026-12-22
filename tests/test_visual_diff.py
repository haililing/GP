"""像素比对算法：用合成图把每条判据钉死，不依赖浏览器。"""

import numpy as np

from platform_app.visual_diff import compare, diff_mask, regions, render_diff


def canvas(width=200, height=120, color=(255, 255, 255)):
    return np.full((height, width, 3), color, dtype=np.int16)


def test_identical_images_have_no_difference():
    image = canvas()
    result = compare(image, image.copy())
    assert result["pixel_diff"] == 0
    assert result["regions"] == []
    assert result["diff_ratio"] == 0


def test_single_block_is_one_region():
    a = canvas()
    b = a.copy()
    b[20:40, 30:60] = (0, 0, 0)
    result = compare(a, b)
    assert result["pixel_diff"] == 20 * 30
    assert len(result["regions"]) == 1
    region = result["regions"][0]
    assert (region["x"], region["y"], region["w"], region["h"]) == (30, 20, 30, 20)
    assert region["px"] == 600


def test_two_far_apart_blocks_are_two_regions():
    a = canvas()
    b = a.copy()
    b[10:20, 10:20] = (0, 0, 0)
    b[80:90, 150:170] = (0, 0, 0)
    result = compare(a, b)
    assert len(result["regions"]) == 2
    assert result["max_region_px"] == 200


def test_tiny_noise_is_dropped_by_minimum_region_size():
    a = canvas()
    b = a.copy()
    b[50, 50] = (0, 0, 0)  # 1 像素
    result = compare(a, b, min_region_px=12)
    assert result["pixel_diff"] == 1
    assert result["regions"] == []


def test_near_colors_are_within_threshold():
    a = canvas(color=(255, 255, 255))
    b = canvas(color=(252, 252, 252))  # 3 个灰阶的差别
    mask = diff_mask(a, b, threshold=0.1)
    assert not mask.any()


def test_obvious_color_change_is_detected():
    a = canvas(color=(255, 255, 255))
    b = canvas(color=(220, 20, 20))
    assert diff_mask(a, b, threshold=0.1).all()


def test_size_mismatch_is_rejected_at_the_mask_level():
    try:
        diff_mask(canvas(100, 100), canvas(120, 100))
    except ValueError as error:
        assert "size mismatch" in str(error)
    else:
        raise AssertionError("尺寸不一致必须由调用方先判 size_changed")


def test_diff_render_marks_changed_pixels_red():
    a = canvas()
    b = a.copy()
    b[0:10, 0:10] = (0, 0, 0)
    mask = diff_mask(a, b)
    rendered = render_diff(b, mask)
    assert tuple(rendered[5, 5]) == (255, 0, 0)
    assert tuple(rendered[50, 50]) != (255, 0, 0)


def test_regions_are_sorted_by_area():
    a = canvas()
    b = a.copy()
    b[0:5, 0:5] = (0, 0, 0)
    b[40:70, 100:160] = (0, 0, 0)
    found = regions(diff_mask(a, b), min_px=1)
    assert found[0]["px"] > found[1]["px"]
