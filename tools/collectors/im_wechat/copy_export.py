import csv
import hashlib
import os
import re
import time
from datetime import datetime
from pathlib import Path

import pyautogui
import pyperclip
import uiautomation as auto


# ====== Config ======
PROJECT_ROOT = Path(__file__).resolve().parents[3]
OUTPUT_DIR = PROJECT_ROOT / "intel_advisor" / "resources" / "data" / "raw"
PAGE_COUNT = 300
WAIT_BEFORE_START = 5
WAIT_AFTER_COPY = 0.35
WAIT_AFTER_PAGING = 1.0
RETRY_PER_PAGE = 3
MIN_TEXT_LEN = 20
PAGING_KEY = "pagedown"
STABILIZE_COPY_COUNT = 1
WAIT_BETWEEN_STABILIZE_COPIES = 0.2
STOP_AFTER_NO_NEW_PAGES = 3
RECENT_DEDUP_WINDOW = 120
SAVE_INTERVAL = 5

# 拖拽框选区域（相对微信窗口宽高的比例）
SELECT_X_START_RATIO = 0.50
SELECT_X_END_RATIO = 0.96
SELECT_Y_START_RATIO = 0.10
SELECT_Y_END_RATIO = 0.86


TIME_PATTERNS = [
    re.compile(r"^\d{1,2}:\d{2}$"),
    re.compile(r"^\d{1,2}:\d{2}:\d{2}$"),
    re.compile(r"^\d{4}[-/]\d{1,2}[-/]\d{1,2}( \d{1,2}:\d{2}(:\d{2})?)?$"),
    re.compile(r"^\d{4}年\d{1,2}月\d{1,2}日( \d{1,2}:\d{2}(:\d{2})?)?$"),
]

SYSTEM_NOISE = (
    "以下是新消息",
    "查看更多消息",
    "撤回了一条消息",
    "拍了拍",
    "加入群聊",
    "邀请",
    "开启了群聊",
    "消息已发出",
)

TERMINAL_TEXT_MARKERS = (
    "PS ",
    "python",
    "PowerShell",
    "命令提示符",
)


def find_wechat_window():
    fg = auto.GetForegroundControl()
    if fg:
        fg_name = (fg.Name or "").lower()
        fg_class = (fg.ClassName or "").lower()
        if fg_class.startswith("qt") and ("微信" in fg_name):
            return fg

    for name in ("微信", "WeChat"):
        win = auto.WindowControl(searchDepth=10, Name=name)
        if win.Exists(0):
            return win

    best = None
    best_area = -1
    for w in auto.GetRootControl().GetChildren():
        if (w.ClassName or "") != "Qt51514QWindowIcon":
            continue
        rect = w.BoundingRectangle
        width = rect.right - rect.left
        height = rect.bottom - rect.top
        area = width * height
        if area > best_area and width > 300 and height > 300:
            best = w
            best_area = area
    return best


def activate_wechat_and_focus_chat():
    win = find_wechat_window()
    if not win:
        return False

    try:
        win.SetActive()
    except Exception:
        return False

    time.sleep(0.2)
    rect = win.BoundingRectangle
    width = rect.right - rect.left
    height = rect.bottom - rect.top
    if width <= 0 or height <= 0:
        return False

    x = int(rect.left + width * 0.72)
    y = int(rect.top + height * 0.42)
    pyautogui.click(x=x, y=y)
    time.sleep(0.08)
    return True


def is_terminal_text(text: str) -> bool:
    s = text.strip()
    if not s:
        return False
    return any(m in s for m in TERMINAL_TEXT_MARKERS)


def is_time_line(text: str) -> bool:
    s = text.strip()
    return any(p.match(s) for p in TIME_PATTERNS)


def is_system_noise(text: str) -> bool:
    s = text.strip()
    return any(k in s for k in SYSTEM_NOISE)


def looks_like_sender(line: str) -> bool:
    s = line.strip()
    if not s:
        return False
    if is_time_line(s):
        return False
    if len(s) > 30:
        return False
    if "http://" in s or "https://" in s:
        return False
    punctuation_hits = sum(ch in s for ch in "，。；！？,.!?")
    return punctuation_hits <= 1


def normalize_lines(raw_text: str):
    lines = []
    for x in raw_text.splitlines():
        s = x.strip()
        if not s:
            continue
        if is_system_noise(s):
            continue
        lines.append(s)
    return lines


def parse_inline_sender_content(line: str):
    s = line.strip()
    if not s:
        return None
    split_positions = [i for i, ch in enumerate(s) if ch in (":", "：")]
    for pos in reversed(split_positions):
        sender = s[:pos].strip()
        content = s[pos + 1 :].strip()
        if not sender or not content:
            continue
        if len(sender) > 40:
            continue
        return sender, content
    return None


def message_key(msg):
    return f"{msg.get('sender', '')}|{msg.get('time', '')}|{msg.get('content', '')}"


def merge_with_recent_window_dedup(all_msgs, page_msgs, recent_window=RECENT_DEDUP_WINDOW):
    recent_keys = {message_key(m) for m in all_msgs[-recent_window:]}
    added = 0
    for m in page_msgs:
        k = message_key(m)
        if k in recent_keys:
            continue
        all_msgs.append(m)
        recent_keys.add(k)
        added += 1
        if len(recent_keys) > recent_window * 2:
            recent_keys = {message_key(x) for x in all_msgs[-recent_window:]}
    return all_msgs, added


def deduplicate_page_messages(messages):
    seen = set()
    result = []
    for m in messages:
        k = message_key(m)
        if k in seen:
            continue
        seen.add(k)
        result.append(m)
    return result


def is_message_like_line(line: str) -> bool:
    s = line.strip()
    if not s:
        return False
    if is_time_line(s):
        return False
    if is_system_noise(s):
        return False
    return True


def parse_lines_to_messages(lines):
    messages = []
    current_sender = ""
    current_time = ""
    content_buf = []

    def flush():
        nonlocal content_buf
        content = "\n".join(content_buf).strip()
        if content:
            sender = current_sender if current_sender else "我"
            messages.append({"sender": sender, "time": current_time, "content": content})
        content_buf = []

    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        inline_msg = parse_inline_sender_content(line)
        if inline_msg:
            if content_buf:
                flush()
            sender, content = inline_msg
            messages.append({"sender": sender, "time": current_time, "content": content})
            i += 1
            continue
        if is_time_line(line):
            if content_buf:
                flush()
            current_time = line
            i += 1
            continue
        if looks_like_sender(line):
            nxt = lines[i + 1] if i + 1 < n else ""
            sender_like = len(line) <= 20 and not any(ch in line for ch in "，。；！？,.!?[]")
            if nxt and (is_time_line(nxt) or (sender_like and is_message_like_line(nxt))):
                if content_buf:
                    flush()
                current_sender = line
                i += 1
                continue
        content_buf.append(line)
        i += 1

    if content_buf:
        flush()
    return messages


def deduplicate_messages(messages):
    seen = set()
    result = []
    for m in messages:
        key = f"{m['time']}|{m['sender']}|{m['content']}"
        h = hashlib.md5(key.encode("utf-8")).hexdigest()
        if h in seen:
            continue
        seen.add(h)
        result.append(m)
    return result


def copy_visible_chat_text() -> str:
    pyperclip.copy("")
    pyautogui.hotkey("ctrl", "a")
    time.sleep(0.12)
    pyautogui.hotkey("ctrl", "c")
    time.sleep(WAIT_AFTER_COPY)
    return pyperclip.paste()


def drag_select_and_copy_chat_text(win) -> str:
    pyperclip.copy("")
    rect = win.BoundingRectangle
    width = rect.right - rect.left
    height = rect.bottom - rect.top
    if width <= 0 or height <= 0:
        return ""

    start_x = int(rect.left + width * SELECT_X_START_RATIO)
    start_y = int(rect.top + height * SELECT_Y_START_RATIO)
    end_x = int(rect.left + width * SELECT_X_END_RATIO)
    end_y = int(rect.top + height * SELECT_Y_END_RATIO)

    pyautogui.moveTo(start_x, start_y, duration=0.08)
    pyautogui.dragTo(end_x, end_y, duration=0.25, button="left")
    time.sleep(0.08)
    pyautogui.hotkey("ctrl", "c")
    time.sleep(WAIT_AFTER_COPY)
    return pyperclip.paste()


def get_group_name_from_window():
    win = find_wechat_window()
    if not win:
        return None
    name = (win.Name or "").strip()
    if not name:
        return None
    for suffix in (" - 微信", " - WeChat", "- 微信", "- WeChat"):
        if name.endswith(suffix):
            name = name[: -len(suffix)].strip()
            break
    m = re.match(r"^(.+?)\s*\(\d+\)\s*$", name)
    if m:
        name = m.group(1).strip()
    if name and len(name) < 80:
        return name
    return None


def sanitize_filename(name: str) -> str:
    invalid = r'<>:"/\|?*'
    for ch in invalid:
        name = name.replace(ch, "_")
    name = re.sub(r"\s+", "_", name)
    return name[:50] if len(name) > 50 else name


def get_output_filename():
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    date_str = datetime.now().strftime("%Y-%m-%d_%H")
    group = get_group_name_from_window()
    base = f"{sanitize_filename(group)}_{date_str}" if group else f"wechat_{date_str}"
    return str(OUTPUT_DIR / f"{base}.csv")


def load_csv(path):
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            rows = []
            for r in reader:
                if r.get("sender") or r.get("content"):
                    rows.append(
                        {
                            "sender": r.get("sender", ""),
                            "time": r.get("time", ""),
                            "content": r.get("content", ""),
                        }
                    )
            return rows
    except Exception:
        return []


def save_csv(path, rows, append=False):
    existing = load_csv(path) if append and os.path.exists(path) else []
    seen = {message_key(m) for m in existing}
    merged = list(existing)
    for m in rows:
        k = message_key(m)
        if k not in seen:
            seen.add(k)
            merged.append(m)
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["sender", "time", "content"])
        for r in merged:
            writer.writerow([r["sender"], r["time"], r["content"]])


def main():
    print("请先打开目标微信群，脚本会自动切到微信并点击聊天区。")
    print(f"{WAIT_BEFORE_START} 秒后开始采集...")
    time.sleep(WAIT_BEFORE_START)

    if not activate_wechat_and_focus_chat():
        print("未找到微信窗口或无法激活微信，请确认微信已打开。")
        return

    output_file = get_output_filename()
    print(f"本次导出将追加到: {os.path.abspath(output_file)}")
    all_msgs = []
    win = find_wechat_window()
    if not win:
        print("未找到微信窗口或无法激活微信，请确认微信已打开。")
        return

    no_new_pages = 0
    for page in range(1, PAGE_COUNT + 1):
        page_msgs = []
        debug_preview = ""
        success = False
        for _ in range(STABILIZE_COPY_COUNT):
            text = ""
            for _ in range(RETRY_PER_PAGE):
                if not activate_wechat_and_focus_chat():
                    continue
                text = copy_visible_chat_text()
                if len(text.strip()) < MIN_TEXT_LEN or is_terminal_text(text):
                    text = drag_select_and_copy_chat_text(win)
                debug_preview = re.sub(r"\s+", " ", text.strip())[:120]
                if len(text.strip()) < MIN_TEXT_LEN:
                    continue
                if is_terminal_text(text):
                    time.sleep(0.12)
                    continue
                success = True
                break
            if not success:
                continue
            lines = normalize_lines(text)
            msgs = parse_lines_to_messages(lines)
            msgs = deduplicate_messages(msgs)
            page_msgs = deduplicate_messages(page_msgs + msgs)
            time.sleep(WAIT_BETWEEN_STABILIZE_COPIES)

        if not success:
            print(f"第 {page} 页: 复制到的文本太短，可能焦点不在聊天区，停止。")
            if debug_preview:
                print(f"   复制预览: {debug_preview}")
            break

        all_msgs, new_count = merge_with_recent_window_dedup(
            all_msgs, page_msgs, recent_window=RECENT_DEDUP_WINDOW
        )

        print(f"第 {page} 页: 新增 {new_count} 条，累计 {len(all_msgs)} 条")
        print(f"   复制预览: {debug_preview}")

        if page % SAVE_INTERVAL == 0 and all_msgs:
            try:
                save_csv(output_file, all_msgs, append=True)
                print(f"   [已保存] 第 {page} 页后增量写入完成")
            except Exception as e:
                print(f"   [警告] 增量保存失败: {e}")

        if new_count == 0:
            no_new_pages += 1
            if no_new_pages >= STOP_AFTER_NO_NEW_PAGES:
                print(f"连续 {STOP_AFTER_NO_NEW_PAGES} 页无新增，停止采集。")
                break
        else:
            no_new_pages = 0

        if not activate_wechat_and_focus_chat():
            print(f"第 {page} 页: 翻页前无法重新激活微信，尝试继续。")
        pyautogui.press(PAGING_KEY)
        time.sleep(WAIT_AFTER_PAGING)

    save_csv(output_file, all_msgs, append=True)
    print(f"完成，已保存到: {os.path.abspath(output_file)}")


if __name__ == "__main__":
    main()
