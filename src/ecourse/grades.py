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

# 學校的總成績欄位會用的名稱（比對時不分大小寫）；它是其他項目加起來的結果，不是一個項目。
TOTAL_NAMES = frozenset({"總成績", "總分", "課程總分", "total", "total score", "total grade", "course total"})

# 例如「Midterm (15%)」：抓出名稱「Midterm」和比重「15」。
_WEIGHT_PATTERN = re.compile(r"^(.*?)\s*[(（]\s*(\d+(?:\.\d+)?)\s*[%％]\s*[)）]$")
# 例如「85」、「85.5 / 100」、「85 分」、「85%」。整段都要符合，「A+」或「通過」就不算數字。
_SCORE_PATTERN = re.compile(r"^(\d+(?:\.\d+)?)\s*(?:分|%|％)?(?:\s*/\s*(\d+(?:\.\d+)?)\s*分?)?$")
# 只打分數、沒有寫滿分也沒有單位，例如「83」。
_PLAIN_NUMBER = re.compile(r"^\d+(?:\.\d+)?$")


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


def item_key(name: str, occurrence: int = 1) -> str:
    """成績項目的代號：同一門課第幾個叫這個名字的。大小寫和多餘的空白不算不同。

    不用學校的編號，因為老師插入欄位時，後面每一欄的編號都會變。
    """
    return f"{occurrence}:{' '.join(name.split()).casefold()}"


def same_grade(first: str | None, second: str | None) -> bool:
    """兩個成績是不是一樣：「81」和「81.00 / 100」算一樣。"""
    first_score = parse_score(first)
    second_score = parse_score(second)
    if first_score is None or second_score is None:
        return (first or "").strip() == (second or "").strip()
    return first_score[:2] == second_score[:2]


def clean_grade(text: str, school_text: str | None) -> str | None:
    """整理使用者打的成績；不是數字就回傳 None。

    學校有寫滿分時，只打分數就沿用學校的滿分：學校是 40 / 50，打 45 代表 45 / 50，不是 45 / 100。
    """
    text = text.strip()
    if parse_score(text) is None:
        return None
    school_score = parse_score(school_text)
    if school_score is not None and not school_score[2] and _PLAIN_NUMBER.match(text):
        return f"{text} / {format_number(school_score[1])}"
    return text


def page_position(remote_id: str) -> int:
    """成績在學校頁面上是第幾欄，用來照原本的順序排列。"""
    parts = remote_id.split(":")  # 格式是「score:課程編號:第幾欄:標題」
    if len(parts) >= 4 and parts[0] in {"score", "gradebook"} and parts[2].isdigit():
        return int(parts[2])
    return 10_000  # 作業和測驗的成績沒有欄位順序，排在最後面


def repeated_coursework(items: list[dict]) -> set[str]:
    """找出跟成績頁重複的作業和測驗，回傳它們的編號。

    名稱相同就是重複。同一個測驗在兩邊的名稱也可能不同（一邊中文、一邊英文），所以分數和比重都一樣的也算。
    成績頁的每一欄只能配對一次，剛好同分又同比重的另一個測驗才不會一起被藏起來。
    """
    gradebook = []  # 成績頁上的項目
    coursework = []  # 作業和測驗
    for item in items:
        if item.get("kind") != "grade":
            coursework.append(item)
        elif item.get("grade_text"):
            gradebook.append(item)

    coursework_names = set()  # 作業和測驗的名稱
    for item in coursework:
        coursework_names.add(item_key(split_weight(str(item.get("title") or ""))[0]))
    gradebook_names = set()  # 成績頁上的名稱
    unmatched = []  # 成績頁上還沒配對的（分數, 比重）；名稱已經對得上的不用再比
    for item in gradebook:
        name, weight = split_weight(str(item.get("title") or ""))
        gradebook_names.add(item_key(name))
        if item_key(name) not in coursework_names:
            unmatched.append((item["grade_text"], weight))

    repeated = set()  # 重複的作業和測驗的編號
    for item in coursework:
        name, weight = split_weight(str(item.get("title") or ""))
        if item_key(name) in gradebook_names:
            repeated.add(item["id"])
            continue
        if weight is None:
            weight = item.get("grade_weight")  # 作業頁、測驗頁上寫的「成績比重」
        if not weight or not item.get("grade_text"):
            continue  # 沒有比重或比重是 0 時，只剩分數可以比，不夠確定是同一項
        for position, (grade_text, page_weight) in enumerate(unmatched):
            if page_weight == weight and same_grade(grade_text, item["grade_text"]):
                repeated.add(item["id"])
                del unmatched[position]
                break
    return repeated


def make_row(key: str, item: dict, edit: dict) -> dict:
    """合併學校的資料和使用者自己改的內容，變成要顯示的一列。

    item 是學校的成績；edit 是使用者改的內容。有改就用使用者的，沒改才用學校的，兩邊的值都會留在列裡。
    使用者自己新增的項目，item 是空的。
    """
    added = not item  # 是不是使用者自己新增的項目
    if added:
        name, school_weight = edit["name"], None
    else:
        name, school_weight = split_weight(str(item.get("title") or ""))
        if school_weight is None:
            school_weight = item.get("grade_weight")  # 作業頁、測驗頁上寫的「成績比重」
    school_grade = item.get("grade_text") or None  # 還沒有公布就是 None

    custom_weight = edit.get("weight")  # 沒有改就是 None
    custom_grade = edit.get("grade_text")
    if not added and custom_grade is not None and same_grade(custom_grade, school_grade):
        custom_grade = None  # 學校後來公布的跟使用者填的一樣，就不算改過
    weight = school_weight if custom_weight is None else custom_weight
    grade_text = school_grade if custom_grade is None else custom_grade
    score = parse_score(grade_text)
    return {
        "id": item.get("id"),
        "key": key,
        "name": name,
        "kind": item.get("kind"),
        "added": added,
        "from_coursework": not added and item.get("kind") != "grade",
        # 學校公布的總成績；使用者替它填過比重或成績時，照一般項目處理，填的內容才看得到。
        "is_total": item.get("kind") == "grade" and weight is None and not edit and name.casefold() in TOTAL_NAMES,
        "weight": weight,
        "weight_text": format_number(weight) if weight is not None else None,
        "school_weight_text": format_number(school_weight) if school_weight is not None else None,
        "custom_weight_text": format_number(custom_weight) if custom_weight is not None else None,
        "grade_text": grade_text,
        "school_grade_text": school_grade,
        "custom_grade_text": custom_grade,
        "seen_grade_text": edit.get("school_grade_text"),  # 使用者改成績當時，學校的成績是什麼
        # 使用者改完之後學校的成績又變了，要提醒使用者選一個。
        "school_changed": custom_grade is not None and school_grade is not None and not same_grade(edit.get("school_grade_text"), school_grade),
        "score": score,
        "percent": score_percent(score),
    }


def build_rows(items: list[dict], edits: dict[str, dict] | None = None) -> list[dict]:
    """把一門課的成績整理成要顯示的列，跟成績頁重複的作業和測驗不列出。

    edits 是使用者自己改過或新增的內容，格式是「項目代號 -> 內容」，依新增的先後排列。
    """
    edits = edits or {}
    gradebook = []  # 成績頁上的項目
    coursework = []  # 作業和測驗
    gradebook_has_weight = False  # 成績頁自己有沒有寫比重
    graded_names = set()  # 已經有分數的作業和測驗
    for item in items:
        if item.get("kind") != "grade":
            coursework.append(item)
            if item.get("grade_text"):
                graded_names.add(item_key(split_weight(str(item.get("title") or ""))[0]))
        elif item.get("grade_text"):
            gradebook.append(item)
            if split_weight(str(item.get("title") or ""))[1]:
                gradebook_has_weight = True
    gradebook.sort(key=lambda item: page_position(str(item.get("remote_item_id") or "")))
    coursework.sort(key=lambda item: str(item.get("due_at") or item.get("due_date") or "9999"))  # 照截止時間，沒有的排最後

    repeated = repeated_coursework(items)  # 跟成績頁重複的作業和測驗的編號
    rows = []  # 最後要顯示的列
    seen = {}  # 名稱 -> 到目前為止出現幾次，用來避免重複，也用來分辨同名的兩欄
    used = set()  # 已經列出來的項目代號
    for item in gradebook + coursework:
        name = split_weight(str(item.get("title") or ""))[0]
        first_key = item_key(name)  # 當作這個名稱的代表，不分大小寫
        if item.get("kind") != "grade":
            # 成績頁自己有兩欄同名時都要保留，那是老師真的開了兩欄；作業跟前面同名就不重複列。
            if first_key in seen:
                continue
            # 名稱不同但其實是同一項，也不重複列；使用者改過的那一項要留著，不然改的內容會不見。
            if item.get("id") in repeated and first_key not in edits:
                continue
            # 成績頁有比重就以它為準。同一份作業在兩邊的名稱常常不一樣，兩邊的比重都用會重複計分。
            if gradebook_has_weight:
                item = {**item, "grade_weight": None}
            if not item.get("grade_text"):
                if first_key in graded_names:
                    continue  # 有另一份同名而且有分數的，列那一份
                if item.get("grade_weight") is None and first_key not in edits:
                    continue  # 沒有分數也沒有比重，沒有東西可以列
        seen[first_key] = seen.get(first_key, 0) + 1
        key = item_key(name, seen[first_key])
        rows.append(make_row(key, item, edits.get(key, {})))
        used.add(key)

    # 使用者自己新增的項目排在最後。學校後來公布同名的成績時，上面已經合併成一列，這裡就不再列。
    for key, edit in edits.items():
        if edit.get("name") and key not in used:
            rows.append(make_row(key, {}, edit))

    ordered = []  # 一般項目，照原本的順序
    totals = []  # 學校公布的總成績，固定放在最下面
    for row in rows:
        if row["is_total"]:
            totals.append(row)
        else:
            ordered.append(row)
    return ordered + totals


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
        if not row["weight"] or row["grade_text"] is None:
            continue  # 沒寫比重、比重是 0，或還沒有成績，都不列入計算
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
