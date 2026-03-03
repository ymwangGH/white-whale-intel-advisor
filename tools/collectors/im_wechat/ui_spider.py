import csv
import hashlib
import os
import time

import uiautomation as auto

# --- 配置参数 ---
OUTPUT_FILE = "wechat_history.csv"
SCROLL_COUNT = 50
WAIT_TIME = 1.0

WINDOW_NAME_CANDIDATES = ("微信", "WeChat")
CHAT_LIST_NAME_CANDIDATES = ("消息", "Messages", "聊天消息", "聊天记录")
MESSAGE_NODE_TYPES = ("ListItemControl", "DataItemControl", "CustomControl")
DEBUG_SAMPLE_LIMIT = 5


def get_msg_hash(msg_data):
    s = f"{msg_data['time']}_{msg_data['sender']}_{msg_data['content']}"
    return hashlib.md5(s.encode("utf-8")).hexdigest()


def iter_controls(root, max_depth=10, depth=0):
    if depth > max_depth:
        return
    for child in root.GetChildren():
        yield child, depth + 1
        yield from iter_controls(child, max_depth=max_depth, depth=depth + 1)


def find_wechat_window():
    foreground = auto.GetForegroundControl()
    if foreground:
        fg_name = (foreground.Name or "").lower()
        fg_class = (foreground.ClassName or "").lower()
        if fg_class.startswith("qt") and ("微信" in fg_name or "wechat" in fg_name):
            return foreground

    for name in WINDOW_NAME_CANDIDATES:
        win = auto.WindowControl(searchDepth=10, Name=name)
        if win.Exists(0):
            return win

    return auto.WindowControl(searchDepth=10, ClassName="Qt51514QWindowIcon")


def extract_message_like_count(control):
    count = 0
    for child in control.GetChildren():
        ct = child.ControlTypeName
        if ct in ("ListItemControl", "DataItemControl"):
            count += 1
    return count


def count_named_descendants(control, max_depth=4):
    count = 0
    for child, _ in iter_controls(control, max_depth=max_depth):
        if (child.Name or "").strip():
            count += 1
    return count


def build_chat_candidate_score(control):
    item_count = extract_message_like_count(control)
    named_count = count_named_descendants(control, max_depth=4)
    type_bonus_map = {"ListControl": 20, "PaneControl": 15, "DocumentControl": 12, "CustomControl": 8}
    type_bonus = type_bonus_map.get(control.ControlTypeName, 0)
    name = (control.Name or "").strip()
    sidebar_penalty = 10 if name in ("会话", "通讯录", "联系人", "聊天信息") else 0
    score = item_count * 8 + named_count + type_bonus - sidebar_penalty
    return score, item_count, named_count


def get_chat_candidates(wechat_window, max_depth=14):
    candidates = []
    candidate_types = {"ListControl", "PaneControl", "DocumentControl", "CustomControl"}
    for ctrl, depth in iter_controls(wechat_window, max_depth=max_depth):
        if ctrl.ControlTypeName not in candidate_types:
            continue
        score, item_count, named_count = build_chat_candidate_score(ctrl)
        if score <= 0:
            continue
        candidates.append(
            {
                "control": ctrl,
                "depth": depth,
                "score": score,
                "item_count": item_count,
                "named_count": named_count,
                "name": (ctrl.Name or "").strip(),
                "type": ctrl.ControlTypeName,
            }
        )
    candidates.sort(key=lambda x: x["score"], reverse=True)
    return candidates


def find_chat_list(wechat_window):
    for name in CHAT_LIST_NAME_CANDIDATES:
        ctrl = wechat_window.ListControl(searchDepth=25, Name=name)
        if ctrl.Exists(0):
            return ctrl
    candidates = get_chat_candidates(wechat_window, max_depth=14)
    if candidates:
        return candidates[0]["control"]
    return None


def flatten_texts(control):
    texts = []
    for child, _ in iter_controls(control, max_depth=6):
        name = (child.Name or "").strip()
        if name:
            texts.append(name)
    if not texts:
        own_name = (control.Name or "").strip()
        if own_name:
            texts.append(own_name)
    seen = set()
    deduped = []
    for t in texts:
        if t not in seen:
            seen.add(t)
            deduped.append(t)
    return deduped


def is_probable_noise_text(text):
    if not text:
        return True
    noise_keywords = (
        "查看更多消息",
        "以下是新消息",
        "消息已发出",
        "撤回了一条消息",
        "拍了拍",
        "开启了群聊",
        "邀请",
        "加入了群聊",
    )
    return any(k in text for k in noise_keywords)


def parse_message_parts(text_parts):
    parts = [p.strip() for p in text_parts if p and p.strip()]
    if not parts:
        return None, None
    parts = [p for p in parts if not is_probable_noise_text(p)]
    if not parts:
        return None, None
    if len(parts) == 1:
        return "", parts[0]
    content = max(parts, key=len)
    info_parts = [p for p in parts if p != content]
    info = " | ".join(info_parts)
    return info, content


def get_message_nodes(chat_list):
    direct_children = chat_list.GetChildren()
    direct_nodes = [c for c in direct_children if c.ControlTypeName in MESSAGE_NODE_TYPES]
    if len(direct_nodes) >= 3:
        return direct_nodes

    candidates = []
    for ctrl, depth in iter_controls(chat_list, max_depth=8):
        if ctrl.ControlTypeName not in MESSAGE_NODE_TYPES:
            continue
        texts = flatten_texts(ctrl)
        if 1 <= len(texts) <= 20:
            candidates.append((ctrl, depth))
    candidates.sort(key=lambda x: x[1])
    return [c[0] for c in candidates]


def print_message_nodes_debug(chat_list, limit=DEBUG_SAMPLE_LIMIT):
    nodes = get_message_nodes(chat_list)
    print(f"   - 调试: 当前消息节点数量={len(nodes)}")
    for i, node in enumerate(nodes[:limit], start=1):
        texts = flatten_texts(node)
        print(
            f"     {i}. type={node.ControlTypeName} "
            f"name={(node.Name or '<空>').strip()} "
            f"texts={texts[:6]}"
        )


def print_chat_candidates_debug(wechat_window, limit=10):
    candidates = get_chat_candidates(wechat_window, max_depth=14)
    if not candidates:
        print("   - 候选容器: 无")
        return

    print(f"   - 候选容器 Top {min(limit, len(candidates))}:")
    for i, c in enumerate(candidates[:limit], start=1):
        display_name = c["name"] if c["name"] else "<空>"
        print(
            f"     {i}. type={c['type']} name={display_name} "
            f"depth={c['depth']} score={c['score']} "
            f"items={c['item_count']} names={c['named_count']}"
        )


def scrape_wechat():
    wechat_window = find_wechat_window()
    if not wechat_window.Exists(0):
        print("❌ 错误：未发现微信窗口，请先打开微信并进入目标群聊。")
        return
    try:
        wechat_window.SetActive()
        time.sleep(0.5)
    except Exception:
        pass

    chat_list = find_chat_list(wechat_window)
    if not chat_list:
        print("❌ 错误：未找到聊天记录列表，请确保微信窗口在最前且进入了聊天界面。")
        print("🔎 调试信息：")
        print(f"   - 当前窗口名: {wechat_window.Name}")
        print(f"   - 当前窗口类名: {wechat_window.ClassName}")
        print_chat_candidates_debug(wechat_window, limit=12)
        return

    seen_hashes = set()
    all_data = []
    if not os.path.exists(OUTPUT_FILE):
        with open(OUTPUT_FILE, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(["时间/昵称信息", "内容"])

    print(f"🚀 开始抓取，计划翻页 {SCROLL_COUNT} 次...")
    for i in range(SCROLL_COUNT):
        messages = get_message_nodes(chat_list)
        new_count = 0
        for msg in messages:
            text_parts = flatten_texts(msg)
            info, content = parse_message_parts(text_parts)
            if not content:
                continue
            msg_obj = {"time": info, "sender": "", "content": content}
            m_hash = get_msg_hash(msg_obj)
            if m_hash not in seen_hashes:
                seen_hashes.add(m_hash)
                all_data.append([info, content])
                new_count += 1

        print(f"第 {i+1} 页: 抓取到 {new_count} 条新消息 (累计: {len(all_data)})")
        if i == 0 and new_count == 0:
            print("🔎 首屏抓取为 0，输出消息节点调试信息：")
            print_message_nodes_debug(chat_list)

        if new_count > 0:
            with open(OUTPUT_FILE, "a", newline="", encoding="utf-8-sig") as f:
                writer = csv.writer(f)
                writer.writerows(all_data[-new_count:])

        chat_list.SendKeys("{PAGEUP}")
        time.sleep(WAIT_TIME)

    print(f"✅ 抓取完成！数据已保存在: {os.path.abspath(OUTPUT_FILE)}")


if __name__ == "__main__":
    print("📢 请在 5 秒内将微信群聊窗口置于最前...")
    time.sleep(5)
    scrape_wechat()
