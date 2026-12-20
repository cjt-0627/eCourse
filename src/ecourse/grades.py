"""成績頁的計算：把校方的成績文字整理成分數、比重和加權結果。

這個檔案只做計算，不碰資料庫也不連線，所以可以直接拿字串來測試。
"""
from __future__ import annotations

import math
import re

# 背景程序把「這門課的成績頁讀取結果」存在 sync_scopes，用這個名稱跟課程內容的紀錄分開。
GRADE_SCOPE = "course_grades"
# 校方沒有提供滿分時（eeclass 都沒有），當成滿分 100 計算。
DEFAULT_MAXIMUM = 100.0
# 目標試算的拉桿一開始停在幾分。
DEFAULT_TARGET = 80

# 例如「Midterm (15%)」：抓出名稱「Midterm」和比重「15」。
_WEIGHT_PATTERN = re.compile(r"^(.*?)\s*[(（]\s*(\d+(?:\.\d+)?)\s*[%％]\s*[)）]$")
# 例如「85」、「85.5 / 100」、「85 分」、「85%」。整段都要符合，「A+」或「通過」就不算數字。
_SCORE_PATTERN = re.compile(r"^(\d+(?:\.\d+)?)\s*(?:分|%|％)?(?:\s*/\s*(\d+(?:\.\d+)?)\s*分?)?$")


def split_weight(title: str) -> tuple[str, float | None]:
    """把標題拆成名稱和比重；標題沒有寫比重時，比重是 None。"""
    cleaned = title.strip()
    match = _WEIGHT_PATTERN.match(cleaned)
    if match is None or not match.group(1):
        return cleaned, None
    return match.group(1), float(match.group(2))


def parse_score(text: str | None) -> tuple[float, float, bool] | None:
    """回傳（分數, 滿分, 滿分是不是假設的）；不是數字的成績回傳 None。"""
    match = _SCORE_PATTERN.match((text or "").strip())
    if match is None:
        return None
    score = float(match.group(1))
    if match.group(2) is None:
        return score, DEFAULT_MAXIMUM, True
    maximum = float(match.group(2))
    if maximum <= 0:
        return None
    return score, maximum, False


def format_number(value: float) -> str:
    """最多留兩位小數，並去掉多餘的 0：45.00 顯示成 45。"""
    text = f"{value:.2f}"
    return text.rstrip("0").rstrip(".")


def score_percent(score: tuple[float, float, bool] | None) -> str | None:
    """明細長條的長度（0 到 100）；不是數字的成績沒有長條，回傳 None。"""
    if score is None:
        return None
    value, maximum, _assumed = score
    return format_number(min(value / maximum, 1.0) * 100)  # 加分超過滿分時，長條最多畫到底


def page_position(remote_id: str) -> int:
    """成績在學校頁面上是第幾欄，用來照原本的順序排列。"""
    parts = remote_id.split(":")  # 格式是「score:課程編號:第幾欄:標題」
    if len(parts) >= 4 and parts[0] in {"score", "gradebook"} and parts[2].isdigit():
        return int(parts[2])
    return 10_000  # 作業和測驗的成績沒有欄位順序，排在最後面


def build_rows(items: list[dict], custom_weights: dict[str, float] | None = None) -> list[dict]:
    """把一門課的成績整理成要顯示的列，同名的作業成績不重複列出。

    custom_weights 是使用者自己填的比重，格式是「項目代號 -> 比重」。有填就用自己填的，沒填才用學校的。
    """
    custom_weights = custom_weights or {}
    gradebook = []  # 成績頁上的項目
    coursework = []  # 作業、測驗頁面上另外寫的成績
    for item in items:
        if not item.get("grade_text"):
            continue
        if item.get("kind") == "grade":
            gradebook.append(item)
        else:
            coursework.append(item)
    gradebook.sort(key=lambda item: page_position(str(item.get("remote_item_id") or "")))

    rows = []  # 最後要顯示的列
    names = set()  # 成績頁上已經有的名稱，用來避免重複
    seen = {}  # 名稱 -> 到目前為止出現幾次，用來分辨同名的兩欄
    for item in gradebook + coursework:
        name, weight = split_weight(str(item.get("title") or ""))
        is_coursework = item.get("kind") != "grade"
        # 成績頁自己有兩欄同名時都要保留，那是老師真的開了兩欄。
        if is_coursework and name.casefold() in names:
            continue
        names.add(name.casefold())
        seen[name] = seen.get(name, 0) + 1
        # 用名稱當代號，不用學校的編號：老師插入欄位時，後面每一欄的編號都會變。
        key = f"{seen[name]}:{name}"
        custom_weight = custom_weights.get(key)  # 沒有自己填就是 None
        school_weight = weight
        if custom_weight is not None:
            weight = custom_weight
        rows.append({
            "id": item.get("id"),
            "key": key,
            "name": name,
            "weight": weight,
            "school_weight_text": format_number(school_weight) if school_weight is not None else None,
            "custom_weight_text": format_number(custom_weight) if custom_weight is not None else None,
            "weight_text": format_number(weight) if weight is not None else None,
            "grade_text": item["grade_text"],
            "score": parse_score(item["grade_text"]),
            "percent": score_percent(parse_score(item["grade_text"])),
            "kind": item.get("kind"),
            "from_coursework": is_coursework,
        })
    return rows


def build_progress(published_weight: float, earned: float, has_text_grade: bool) -> dict:
    """總分進度條要用的數字：已拿到、已失去、還沒公布，以及目標試算的範圍。"""
    got = round(earned, 2)  # 已拿到的分數
    lost = max(0.0, round(published_weight, 2) - got)  # 已失去的分數；有加分時不會變成負的
    remaining = max(0.0, 100.0 - round(published_weight, 2))  # 還沒公布的比重
    scale = max(100.0, got + lost + remaining)  # 整條代表幾分；加分讓總和超過 100 時才會變大

    segments = []  # 由左到右的每一段，start 和 width 都是百分比
    start = 0.0  # 下一段從哪裡開始
    for kind, size in (("earned", got), ("lost", lost), ("remaining", remaining)):
        if size <= 0:
            continue
        segments.append({"kind": kind, "start": format_number(start), "width": format_number(size / scale * 100)})
        start += size / scale * 100

    target = None  # 目標試算；成績全部公布，或已經拿滿 100 分時就不需要
    lowest = math.ceil(got)  # 拉桿的最小值：已經到手的分數不用再當目標
    if remaining > 0 and lowest < 100:
        target = {"lowest": lowest, "default": max(lowest, DEFAULT_TARGET), "best": format_number(got + remaining)}
    return {
        "earned": format_number(got),
        "lost": format_number(lost),
        "remaining": format_number(remaining),
        "scale": format_number(scale),
        "segments": segments,
        "target": target,
        "has_text_grade": has_text_grade,
    }


def summarize(rows: list[dict]) -> dict | None:
    """算出已公布的比重和加權得分；沒有可用的比重時回傳 None。"""
    published_weight = 0.0  # 已公布的比重總和
    earned = 0.0  # 目前拿到的加權分數
    assumed_maximum = False  # 有沒有用到「滿分 100」的假設
    has_text_grade = False  # 有沒有「有比重但成績不是數字」的項目
    for row in rows:
        if not row["weight"]:
            continue  # 沒寫比重，或比重是 0，都不列入計算
        if row["score"] is None:
            has_text_grade = True
            continue  # 成績不是數字，沒辦法換算
        score, maximum, assumed = row["score"]
        published_weight += row["weight"]
        earned += row["weight"] * score / maximum
        assumed_maximum = assumed_maximum or assumed
    # 比重加起來超過 100%，代表小項和大項混在一起，硬算會重複計分。
    if published_weight <= 0 or published_weight > 100.01:
        return None
    return {
        "published_weight": format_number(published_weight),
        "earned": format_number(earned),
        "average": format_number(earned / published_weight * 100),
        "assumed_maximum": assumed_maximum,
        "progress": build_progress(published_weight, earned, has_text_grade),
    }
