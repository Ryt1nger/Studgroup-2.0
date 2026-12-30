"""Manual-only controls from StudGroup 26562ec.

Port the widget readers from ranepa_captcha and ranepa_rotate and the
owner-driven submission from ranepa_manual_captcha. No angle inference,
solver imports or provider requests. Scope every DOM read to the widget.
"""
import math
from typing import Any


async def _read_verified_handle_centers(
    region: Any, boxes: list[dict[str, float]], *, only_index: int | None = None
) -> list[tuple[float, float]] | None:
    """Read the starting centers of CSS-styled *native* range thumbs.

    The observed StormWall widget has two native inputs, not separate
    handle elements. Chromium's getComputedStyle(input, pseudo) does NOT
    expose the thumb width reliably; read explicit CSSOM width/height
    declarations instead. If the relevant thumb CSS is inaccessible or
    ambiguous, return None before a mouse press.
    """
    try:
        inputs = await region.query_selector_all('input[type="range"]')
        if len(boxes) != 2 or len(inputs) != 2:
            return None
        if only_index is not None and only_index not in (0, 1):
            return None
        centers = []
        for index in (0, 1) if only_index is None else (only_index,):
            box = boxes[index]
            sample = await inputs[index].evaluate(
                """(el) => {
                    if (!el.isConnected || el.type !== 'range'
                        || el.disabled || el.classList.contains('disable-sl')) return null;
                    const rect = el.getBoundingClientRect();
                    const style = getComputedStyle(el);
                    if (style.direction !== 'ltr'
                        || style.writingMode !== 'horizontal-tb'
                        || style.transform !== 'none'
                        || style.pointerEvents === 'none'
                        || style.appearance !== 'none'
                        || style.visibility !== 'visible') return null;
                    const minimum = Number(el.min);
                    const maximum = Number(el.max);
                    const value = el.valueAsNumber;
                    if (![minimum, maximum, value].every(Number.isFinite)
                        || maximum <= minimum || value !== minimum) return null;

                    // Only explicit numeric pixel dimensions from matching,
                    // accessible ::-webkit-slider-thumb CSS rules are valid.
                    // getComputedStyle(el, '::-webkit-slider-thumb') can return
                    // the *input's* width, so never use that as thumb geometry.
                    const matches = [];
                    const scan = (rules) => {
                        for (const rule of rules) {
                            if (rule.cssRules) scan(rule.cssRules);
                            if (!rule.selectorText || !rule.style) continue;
                            for (const selector of rule.selectorText.split(',')) {
                                const m = selector.trim().match(/^(.*)::-webkit-slider-thumb$/);
                                if (!m) continue;
                                try {
                                    if (el.matches(m[1].trim())) {
                                        if (rule.style.width && rule.style.height) {
                                            matches.push([rule.style.width, rule.style.height]);
                                        }
                                    }
                                } catch (_) {
                                    // Unsupported or compound pseudo selector.
                                }
                            }
                        }
                    };
                    for (const sheet of el.ownerDocument.styleSheets) {
                        try { scan(sheet.cssRules); } catch (_) {
                            // Cross-origin or otherwise inaccessible CSS.
                            return null;
                        }
                    }
                    const unique = [...new Set(matches.map(pair => pair.join('|')))];
                    if (unique.length !== 1) return null;
                    const parsePx = (s) => /^\\d+(?:\\.\\d+)?px$/.test(s)
                        ? Number(s.slice(0, -2)) : NaN;
                    const [thumbWidth, thumbHeight] = unique[0].split('|').map(parsePx);
                    if (!Number.isFinite(thumbWidth) || !Number.isFinite(thumbHeight)
                        || thumbWidth < 16 || thumbWidth > 85
                        || thumbHeight < 16 || thumbHeight > 70
                        || thumbWidth >= rect.width / 2
                        || Math.abs(rect.height - 30) > 5) return null;
                    const x = rect.left + thumbWidth / 2;
                    const y = rect.top + rect.height / 2;
                    const hit = el.ownerDocument.elementFromPoint(x, y);
                    if (hit !== el) return null;
                    return {
                        x, y,
                        box: {x: rect.x, y: rect.y,
                              width: rect.width, height: rect.height}
                    };
                }""",
            )
            if not isinstance(sample, dict) or not isinstance(sample.get("box"), dict):
                return None
            if any(
                not math.isfinite(float(sample["box"][key]))
                or abs(float(sample["box"][key]) - float(box[key])) > 2
                for key in ("x", "y", "width", "height")
            ):
                return None
            x, y = float(sample["x"]), float(sample["y"])
            if (
                not (math.isfinite(x) and math.isfinite(y))
                or not box["x"] <= x <= box["x"] + box["width"]
                or abs(y - (box["y"] + box["height"] / 2)) > 2
            ):
                return None
            centers.append((x, y))
        return centers
    except Exception:  # noqa: BLE001
        # The CAPTCHA may navigate while CSS is read. Never guess its thumb.
        return None


def _angle_targets(
    angles: tuple[int, int],
    boxes: list[dict[str, float]],
    centers: list[tuple[float, float]],
) -> list[tuple[float, float, float]] | None:
    """Turn two rotation angles into endpoints along measured thumb travel."""
    if len(boxes) != 2 or len(centers) != 2:
        return None
    targets = []
    for angle, box, (start_x, start_y) in zip(angles, boxes, centers, strict=True):
        width = float(box["width"])
        half_thumb = start_x - float(box["x"])
        travel = width - 2 * half_thumb
        # Only one drag is allowed. Zero/small distances are not attempted.
        if not (
            math.isfinite(travel)
            and 16 <= half_thumb * 2 <= 85
            and travel > 100
            and math.isfinite(start_y)
        ):
            return None
        clockwise = angle % 360
        end_x = start_x + travel * (clockwise / 360)
        if not (8 <= end_x - start_x <= travel + 0.5):
            return None
        targets.append((start_x, end_x, start_y))
    return targets


async def _read_original_halves(region: Any) -> tuple[str, str] | None:
    """Read only the two challenge image data URIs from the LK DOM."""
    try:
        data = await region.evaluate(
            """root => {
                const top = root.querySelector('input.slider-top[type="range"]');
                const bottom = root.querySelector('input.slider-bottom[type="range"]');
                const left = root.querySelector('.img-left-block img.img-left');
                const right = root.querySelector('.img-right-block img.img-right');
                if (!top || !bottom || !left || !right) return null;
                if (top.disabled || bottom.disabled
                    || top.classList.contains('disable-sl')
                    || bottom.classList.contains('disable-sl')) return null;
                if (top.min !== '0' || bottom.min !== '0'
                    || top.max !== '360' || bottom.max !== '360'
                    || top.step !== '0.5' || bottom.step !== '0.5'
                    || top.valueAsNumber !== 0 || bottom.valueAsNumber !== 0) return null;
                if (!left.complete || !right.complete
                    || !left.naturalWidth || !right.naturalWidth) return null;
                return [left, right].map(img => {
                    if (!/^data:image\\/(?:png|webp|jpeg);base64,/.test(img.src)
                        || img.src.length > 900000 || img.naturalWidth < 100
                        || img.naturalWidth > 600 || img.naturalHeight < 100
                        || img.naturalHeight > 600) return null;
                    const image = document.createElement('canvas');
                    image.width = img.naturalWidth;
                    image.height = img.naturalHeight;
                    image.getContext('2d').drawImage(img, 0, 0);
                    return image.toDataURL('image/png');
                });
            }"""
        )
        if not isinstance(data, list) or len(data) != 2:
            return None
        if not all(isinstance(part, str) and part.startswith("data:image/png;base64,")
                   and 100 <= len(part) <= 900000 for part in data):
            return None
        return data[0], data[1]
    except Exception:
        return None


async def _slider_boxes(region: Any) -> list[dict[str, float]] | None:
    inputs = await region.query_selector_all('input[type="range"]')
    if len(inputs) != 2:
        return None
    boxes = []
    for index in range(2):
        box = await inputs[index].bounding_box()
        if not box or box["width"] < 150 or box["height"] > 85:
            return None
        boxes.append({key: float(value) for key, value in box.items()})
    if not 0 < boxes[1]["y"] - boxes[0]["y"] <= 140:
        return None
    return boxes


async def preview(region: Any) -> tuple[str, str] | None:
    halves = await _read_original_halves(region)
    if halves is None:
        return None
    boxes = await _slider_boxes(region)
    if not boxes or not await _read_verified_handle_centers(region, boxes):
        return None
    return halves


async def _apply_manual_rotation(
    page: Any, region: Any, angles: tuple[int, int], halves: tuple[str, str],
) -> bool:
    """Apply only the two explicit owner selections to unchanged native controls."""
    if await _read_original_halves(region) != halves:
        return False
    boxes = await _slider_boxes(region)
    if not boxes:
        return False
    centers = await _read_verified_handle_centers(region, boxes)
    if not centers:
        return False
    targets = _angle_targets(angles, boxes, centers)
    if targets is None:
        return False
    for index, (x0, x1, y) in enumerate(targets):
        fresh = await _read_verified_handle_centers(region, boxes, only_index=index)
        if not fresh or abs(fresh[0][0] - x0) > 2 or abs(fresh[0][1] - y) > 2:
            return False
        slider = (await region.query_selector_all('input[type="range"]'))[index]
        if not await slider.evaluate(
            "(el,pt) => el === document.elementFromPoint(...pt)", [x1, y]
        ):
            return False
        await page.mouse.move(x0, y)
        await page.mouse.down()
        try:
            await page.mouse.move(x1, y, steps=10)
        finally:
            await page.mouse.up()
    return True
