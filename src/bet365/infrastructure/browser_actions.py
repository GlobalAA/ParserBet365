import asyncio
import random
import re

from patchright.async_api import Locator

from bet365.application.ports import DEFAULT_TYPE_DELAY_MS

DEFAULT_MOUSE_MOVE_STEPS: tuple[int, int] = (5, 15)
DEFAULT_CLICK_JITTER_RATIO = 0.25
_WORD_CHUNK_PATTERN = re.compile(r"\S+\s*|\s+")


class ElementBoundsError(Exception):
    pass


async def click_locator(
    locator: Locator,
    *,
    move_steps_range: tuple[int, int] = DEFAULT_MOUSE_MOVE_STEPS,
    jitter_ratio: float = DEFAULT_CLICK_JITTER_RATIO,
) -> None:
    await locator.scroll_into_view_if_needed()
    box = await locator.bounding_box()
    if box is None:
        raise ElementBoundsError("Не вдалося визначити координати елемента")

    clamped_jitter = max(0.0, min(jitter_ratio, 0.45))
    offset_x = box["width"] * random.uniform(-clamped_jitter, clamped_jitter)
    offset_y = box["height"] * random.uniform(-clamped_jitter, clamped_jitter)
    x = box["x"] + box["width"] / 2 + offset_x
    y = box["y"] + box["height"] / 2 + offset_y

    steps = random.randint(*move_steps_range)
    mouse = locator.page.mouse
    await mouse.move(x, y, steps=steps)
    await mouse.down(button="left")
    await mouse.up(button="left")


async def type_into_locator(
    locator: Locator,
    text: str,
    *,
    delay_range_ms: tuple[float, float] = DEFAULT_TYPE_DELAY_MS,
    clear_first: bool = False,
    press_enter: bool = False,
) -> None:
    await click_locator(locator)

    keyboard = locator.page.keyboard
    if clear_first:
        await keyboard.press("ControlOrMeta+A")
        await keyboard.press("Backspace")

    for word in _WORD_CHUNK_PATTERN.findall(text):
        delay_ms = random.uniform(*delay_range_ms)
        await keyboard.type(word, delay=delay_ms)

    if press_enter:
        await asyncio.sleep(random.uniform(*delay_range_ms) / 1000.0)
        await keyboard.press("Enter", delay=random.uniform(*delay_range_ms))
