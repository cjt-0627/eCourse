"""成績頁的計算：把校方的成績文字整理成分數、比重和加權結果。

這個檔案只做計算，不碰資料庫也不連線，所以可以直接拿字串來測試。
"""
from __future__ import annotations

import re

# 背景程序把「這門課的成績頁讀取結果」存在 sync_scopes，用這個名稱跟課程內容的紀錄分開。
GRADE_SCOPE = "course_grades"
# 校方沒有提供滿分時（eeclass 都沒有），當成滿分 100 計算。
DEFAULT_MAXIMUM = 100.0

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


def page_position(remote_id: str) -> int:
    """成績在學校頁面上是第幾欄，用來照原本的順序排列。"""
    parts = remote_id.split(":")  # 格式是「score:課程編號:第幾欄:標題」
    if len(parts) >= 4 and parts[0] in {"score", "gradebook"} and parts[2].isdigit():
        return int(parts[2])
    return 10_000  # 作業和測驗的成績沒有欄位順序，排在最後面


def build_rows(items: list[dict]) -> list[dict]:
    """把一門課的成績整理成要顯示的列，同名的作業成績不重複列出。"""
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
    for item in gradebook + coursework:
        name, weight = split_weight(str(item.get("title") or ""))
        is_coursework = item.get("kind") != "grade"
        # 成績頁自己有兩欄同名時都要保留，那是老師真的開了兩欄。
        if is_coursework and name.casefold() in names:
            continue
        names.add(name.casefold())
        rows.append({
            "id": item.get("id"),
            "name": name,
            "weight": weight,
            "weight_text": format_number(weight) if weight is not None else None,
            "grade_text": item["grade_text"],
            "score": parse_score(item["grade_text"]),
            "kind": item.get("kind"),
            "from_coursework": is_coursework,
        })
    return rows


def summarize(rows: list[dict]) -> dict | None:
    """算出已公布的比重和加權得分；沒有可用的比重時回傳 None。"""
    published_weight = 0.0  # 已公布的比重總和
    earned = 0.0  # 目前拿到的加權分數
    assumed_maximum = False  # 有沒有用到「滿分 100」的假設
    for row in rows:
        if not row["weight"] or row["score"] is None:
            continue  # 沒寫比重、比重是 0，或成績不是數字，都不列入計算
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
    }
