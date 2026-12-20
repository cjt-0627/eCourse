from __future__ import annotations

import re


SUPPORTED_LOCALES = {"zh-Hant", "en"}

# Traditional Chinese is the source language. Keeping the source text as the key
# makes untranslated copy fall back safely instead of exposing an internal key.
EN = {
    '跳過': 'Skip',
    '上一步': 'Back',
    '下一步': 'Next',
    '開始使用': 'Get started',
    '使用教學': 'Tutorial',
    '待辦：所有作業與考試一覽': 'To-dos: every assignment and exam in one place',
    '微積分 作業三': 'Calculus – Assignment 3',
    '明天': 'Tomorrow',
    '離散數學 小考': 'Discrete Math – Quiz',
    '3 天後': 'In 3 days',
    '程式設計 專題報告': 'Programming – Project report',
    '下週': 'Next week',
    'eLearn 與 eeclass 的作業、測驗會集中在「待辦」，依期限排序；交了的會自動打勾。': 'Assignments and quizzes from eLearn and eeclass are gathered under To-dos, sorted by due date. Submitted ones are checked off automatically.',
    'eLearn 與 eeclass 的作業與測驗都會彙整在「待辦」，依期限排序並自動標記繳交狀態；也可依課程篩選，或點右上角「新增考試／事件」自行記錄。': 'Assignments and quizzes from eLearn and eeclass are gathered under To-dos, sorted by due date with automatic submission status. Filter by course, or click Add exam/event in the top right to record your own.',
    '課程：教材與成績直接查看': 'Courses: view materials and grades directly',
    '課程：教材、作業測驗、成績與公告': 'Courses: materials, assignments, quizzes, grades, and announcements',
    '微積分': 'Calculus',
    '第 1 週講義.pdf': 'Week 1 notes.pdf',
    '第 2 週講義.pdf': 'Week 2 notes.pdf',
    '作業一': 'Assignment 1',
    '作業三': 'Assignment 3',
    '小考二': 'Quiz 2',
    '期中考': 'Midterm',
    '期中考範圍公告': 'Midterm coverage notice',
    '補課通知': 'Make-up class notice',
    '每門課都有教材、成績與公告，不用再到各平台一層層找。': 'Each course has its materials, grades and announcements, so you no longer dig through each platform.',
    '點進任一門課，就能在同一個頁面切換查看教材、作業與測驗、成績及公告，不用再到各平台一層層找。': 'Open any course to switch between materials, assignments & quizzes, grades, and announcements in one place—no more digging through each platform.',
    '使用已登入狀態開啟原網站': 'Open original site already signed in',
    '按一下就能用 eLearn 或 eeclass 的已登入狀態開啟原網站，不必重新輸入帳密與驗證碼。': 'One click opens the original eLearn or eeclass site already signed in, with no password or verification code to enter.',
    '在「總覽」的平台狀態，或教材與作業頁面按一下「使用已登入狀態開啟」，就能直接開啟已登入的 eLearn 或 eeclass，不必重打帳密與驗證碼。': 'Click Open with signed-in session under Platform status in Overview, or on a material or assignment page, to open eLearn or eeclass already signed in—no password or verification code required.',
    '先到課程設定，選好每門課的來源': 'First, choose a source for each course in Course settings',
    '先到「課程」選好每門課的來源': 'First, choose a source for each course in Courses',
    '離散數學': 'Discrete Mathematics',
    '已選擇': 'Selected',
    '登入後第一次會把 eLearn 與 eeclass 的課程全部抓下來。同一門課兩邊都有時，請選擇要用哪個平台；之後只會更新你選的來源。': 'The first sync after sign-in loads every course from both eLearn and eeclass. When a course exists on both, choose which platform to use; afterwards only your chosen source is updated.',
    '第一次同步會把 eLearn 與 eeclass 的課程全部抓下來。點左側「課程」進入標有「待設定」的課程，選擇要用 eLearn、eeclass，或選「無」表示不使用線上平台。': 'The first sync loads every course from eLearn and eeclass. Click Courses on the left, open any course marked Needs setup, and choose eLearn, eeclass, or None if it does not use an online platform.',
    '學校改密碼時，到「設定」更新帳密': 'When you change your school password, update credentials in Settings',
    '學校會定期要求更換密碼。改完校務密碼後，請到左側「設定 → 連接」重新輸入校務帳密並按「更新並重新連接」，即可繼續自動同步。': 'The school requires periodic password changes. After changing your password, go to Settings → Connections on the left, enter your updated credentials, and click Update and reconnect to keep automatic sync working.',
    '已更新並重新連接': 'Updated and reconnected',
    '平台異常時，到設定按「重試」': 'If a platform has problems, press Retry in Settings',
    '平台異常時，到「設定」按「重試」': 'If a platform has issues, press Retry in Settings',
    '如果某個平台顯示無法使用或同步失敗，到「設定 → 連接設定」按「重試」就會重新登入並抓取。': 'If a platform shows as unavailable or a sync fails, go to Settings → Connection settings and press Retry to sign in and fetch again.',
    '如果某個平台顯示無法使用、同步失敗或需要輸入驗證碼，請到左側「設定 → 連接」按「重試」重新登入抓取。之後隨時可點左下角「使用教學」重看本說明。': 'If a platform shows as unavailable, fails to sync, or needs a verification code, go to Settings → Connections on the left and click Retry to sign in and fetch again. You can replay this tutorial anytime from Tutorial in the bottom-left.',
    '正在抓取你的課程資料…': 'Loading your course data…',
    '第一次會同時讀取 eLearn 與 eeclass，需要一點時間。完成後會自動進入總覽。': 'The first run reads both eLearn and eeclass, which takes a moment. You will be taken to the overview automatically.',
    '第一次會同時讀取 eLearn 與 eeclass，完成後會自動進入總覽。': 'The first run reads both eLearn and eeclass and takes you to the overview when done.',
    '準備中…': 'Preparing…',
    '已完成': 'Done',
    '需要輸入驗證碼才能繼續。': 'A verification code is needed to continue.',
    '先進入總覽': 'Go to overview anyway',
    "課程設定": "Course settings",
    '門課程': 'courses',
    '點選課程查看內容與設定來源。長按課程後拖曳可排序，也可聚焦課程後按 Alt＋方向鍵。': 'Open a course for content and source settings. Press and hold a course, then drag to reorder; or focus it and use Alt + arrow keys.',
    '排序儲存在此瀏覽器': 'Order saved in this browser',
    '待設定': 'Needs setup',
    '選擇資料來源後，即可查看教材與待辦。': 'Choose a source to view materials and to-dos.',
    '設定課程': 'Set up course',
    '選擇一個來源，或選擇「無」停用這門課的線上資料。': 'Choose a source, or None to disable online data for this course.',
    '登入後首次同步會讀取 eLearn 與 eeclass 的課程清單。': 'The first sync loads your courses from eLearn and eeclass.',

    "主要導覽": "Main navigation", "手機導覽": "Mobile navigation",
    "總覽": "Overview", "待辦": "To-dos", "課程": "Courses", "通知": "Notifications", "設定": "Settings", "登出": "Sign out",
    "連接": "Connections", "提醒": "Reminders", "外觀": "Appearance", "系統狀態": "System status",
    "連接設定": "Connection settings", "提醒設定": "Reminder settings", "外觀設定": "Appearance settings",
    "課程詳情": "Course details", "課務詳情": "Coursework details", "手動事件": "Manual event", "公告": "Announcement", "課務摘要": "Coursework digest",
    "語言": "Language", "繁體中文": "Traditional Chinese", "英文": "English", "介面語言會儲存在你的帳號中。": "The interface language is saved to your account.",
    "顯示模式": "Theme", "淺色": "Light", "深色": "Dark", "跟隨系統": "Use system setting",
    "立即同步": "Sync now", "平常會自動同步，通常不需要手動操作。": "Syncing runs automatically; you normally don't need to do this.", "更新課程": "Refresh courses", "今天": "Today", "未來七天": "Next 7 days", "已逾期": "Overdue", "待確認": "Needs confirmation", "待處理": "To do",
    "最近待辦": "Upcoming", "平台狀態": "Platform status", "最近公告": "Recent announcements", "未來七天沒有待辦。": "No to-dos in the next seven days.",
    "尚未連接平台。": "No platform connected.", "連接設定": "Connection settings", "尚無公告。": "No announcements.",
    "最近同步嘗試：": "Latest sync attempt: ", "最近完整成功：": "Latest complete success: ", "下次排程：": "Next scheduled: ",
    "尚無記錄": "No record", "尚未完整成功": "No complete success yet", "使用已登入狀態開啟": "Open with signed-in session",
    "未指定課程": "No course", "期限未提供": "No due date", "待辦": "To-do", "未命名公告": "Untitled announcement", "已讀": "Read", "未讀": "Unread",
    "搜尋": "Search", "標題或課程": "Title or course", "繳交狀態": "Submission status", "全部": "All", "未繳交": "Not submitted", "已繳交": "Submitted",
    "新增考試／事件": "Add exam/event", "繳交狀態待確認": "Submission status unknown", "未命名項目": "Untitled item", "手動建立的考試／事件": "Manually created exam/event",
    "來源：": "Source: ", "校方狀態：": "School status: ", "成績：": "Grade: ", "編輯": "Edit", "刪除": "Delete", "目前沒有待辦。": "No to-dos yet.",
    "沒有符合目前篩選條件的待辦。": "No to-dos match the current filters.", "新增手動事件": "Add manual event", "編輯手動事件": "Edit manual event",
    "標題": "Title", "日期精度": "Date precision", "日期與時間": "Date and time", "只有日期": "Date only", "尚未確定": "Not decided", "日期時間": "Date and time", "取消": "Cancel", "儲存": "Save",
    "請先選擇課程資料來源": "Choose a course data source", "相同課號已合併成同一門課。每門課請選擇 eLearn、eeclass，或選擇「無」表示不使用線上平台；待辦只會使用你選定的平台資料。": "Courses with the same code are merged. Choose eLearn, eeclass, or None for each course; to-dos use only the selected source.",
    "課號待確認": "Course code unknown", "尚未選擇": "Not selected", "不使用線上平台": "No online platform", "未命名課程": "Untitled course", "學期未提供": "No term",
    "目前使用": "In use", "選擇此來源": "Select this source", "無": "None", "目前不使用線上平台": "Not using an online platform", "這門課不使用平台": "Do not use a platform for this course", "查看課程詳情": "View course details", "進入課程": "Open course", "全部課程": "All courses",
    "只看這門課的待辦": "View this course's to-dos", "課程內容": "Course content", "教材": "Materials", "作業與測驗": "Assignments & quizzes", "成績": "Grades", "公告": "Announcements", "開啟／下載": "Open / download", "課程資料來源": "Course data source",
    "正在取得課程": "Loading courses", "登入後首次同步會讀取 eLearn 與 eeclass 的課程清單。同步完成後，請在這裡選擇同課號課程的資料來源。": "The first sync after sign-in loads course lists from eLearn and eeclass. When it finishes, choose a source for courses with the same code here.", "回總覽查看同步狀態": "Return to overview for sync status",
    "通知": "Notification", "標為已讀": "Mark as read", "沒有通知": "No notifications", "同步問題、期限提醒與摘要會出現在這裡。瀏覽器推播尚未開放，站內通知仍可使用。": "Sync issues, deadline reminders, and digests appear here. Browser push is not available yet; in-app notifications still work.",
    "校務帳密": "School credentials", "帳密加密儲存於本機。更新後會重新連接平台。": "Credentials are encrypted and stored locally. Updating them reconnects the platforms.", "目前帳號：": "Current account: ", "校務帳號": "School account", "校務密碼": "School password", "更新並重新連接": "Update and reconnect",
    "平台連接": "Platform connections", "背景服務運作時，每小時檢查並同步；登入失效會使用本機加密保存的帳密自動重新登入。安装专用 Brave 扩充功能后，「使用已登入狀態開啟」会在目前视窗新增分页。校方要求額外驗證時，仍可能需要補填驗證碼。": "While the background service is running, it checks and syncs hourly. Expired sessions are signed in again with locally encrypted credentials. With the dedicated Brave extension installed, Open with signed-in session opens a new tab in the current window. A verification code may still be required by the school.",
    "登入：": "Sign-in: ", "錯誤代碼：": "Error code: ", "重試": "Retry", "解除": "Disconnect", "校方要求驗證碼時顯示於此；過期後需重試。": "A school verification code will appear here when required; retry after it expires.",
    "摘要與提醒": "Digests and reminders", "每日摘要": "Daily digest", "每日時間": "Daily time", "每週摘要": "Weekly digest", "每週時間": "Weekly time", "安靜開始": "Quiet hours start", "安靜結束": "Quiet hours end", "提前提醒（小時，以逗號分隔）": "Advance reminders (hours, comma-separated)", "儲存設定": "Save settings", "瀏覽器推播尚未開放": "Browser push is not available yet", "目前僅支援站內通知。": "Only in-app notifications are currently supported.",
    "服務狀態": "Service status", "資料庫": "Database", "背景服務": "Background service", "最後回報": "Last heartbeat", "執行中／等待工作": "Active / queued jobs", "尚未回報": "No heartbeat yet", "平台與同步": "Platforms and sync", "工作：": "Job: ", "尚未排程": "Not scheduled", "尚未建立平台連接。": "No platform connection has been created.",
    "正常": "Ready", "尚未就緒": "Not ready", "背景同步正常": "Background sync healthy", "背景同步停止": "Background sync stopped", "狀態未知": "Unknown status", "尚無工作": "No jobs",
    "尚未連接": "Not connected", "正在登入，自動辨識驗證碼中": "Signing in and recognizing the verification code", "自動辨識未完成，請輸入驗證碼": "Automatic recognition was incomplete; enter the verification code", "已登入": "Signed in", "帳密不正確": "Invalid credentials", "平台暫時無法使用": "Platform temporarily unavailable", "登入已過期": "Session expired", "部分完成": "Partially complete",
    "等待中": "Queued", "同步中": "Syncing", "等待驗證": "Waiting for verification", "成功": "Succeeded", "失敗": "Failed", "已取消": "Cancelled",
    "內容": "Content", "未命名": "Untitled", "期限": "Due", "測驗關閉": "Quiz closes", "期限日期": "Due date", "開始": "Starts", "日期": "Date", "發布時間": "Published", "評分狀態": "Grading status", "最後檢查": "Last checked",
    "使用已登入狀態開啟平台": "Open platform with signed-in session", "前往原平台": "Open original platform", "課程來源": "Course sources", "來源": "Source", "使用此來源": "Use this source", "不使用": "Do not use",
    "至": "to", "項課務與事件 · 產生於": "coursework items and events · generated at", "事件": "Event", "這段期間沒有課務項目。": "No coursework items in this period.", "找不到摘要": "Digest not found", "摘要可能已超過保留期限，或不屬於目前的擁有者。": "The digest may have expired or may not belong to the current owner.",
    "節次": "Periods", "老師": "Teacher", "課號": "Course no.",
    "選取": "Select", "全選": "Select all", "取消全選": "Deselect all", "下載已選教材": "Download selected",
    "刪除帳號": "Delete account",
    "刪除此帳號與資料庫中所有相關資料（包含校務帳密、平台登入狀態、課程、教材、作業、成績、公告與手動事件）。此操作無法復原。": "Delete this account and all associated data from the database (including school credentials, sessions, courses, materials, assignments, grades, announcements, and manual events). This cannot be undone.",
    "確定要刪除帳號？": "Delete your account?",
    "刪除後會立即清除這個帳號在資料庫中的所有資料，包含已保存的校務帳密、登入狀態、所有課程、教材、作業、成績、公告與手動事件，且無法復原。": "This will immediately remove all data associated with this account from the database, including saved school credentials, sessions, courses, materials, assignments, grades, announcements, and manual events. This action cannot be undone.",
    "我了解這項操作無法復原，確定要刪除帳號與所有資料。": "I understand this cannot be undone and want to delete my account and all data.",
    "確認刪除帳號": "Confirm delete account",
    "還沒有可以統計的課程": "No courses to show yet",
    "請先到「課程」頁選擇課程資料來源，同步後就會在這裡看到成績。": "Choose a data source on the Courses page first. Grades appear here after the next sync.",
    "已公布成績比重": "Published weight", "目前加權得分": "Weighted score so far", "已公布部分平均": "Average of published work",
    "比重": "Weight", "沒有標示比重": "No weight given", "測驗成績": "Quiz score", "作業成績": "Assignment grade",
    "自己填的比重": "Your weight",
    "作業": "Assignment",
    "測驗": "Quiz",
    "自己填的成績": "Entered by you",
    "還沒有公布分數，公布後就會開始計算總分。": "No scores yet. The total is calculated once they are published.",
    "這門課沒有可以計算的比重，按「編輯成績」填上就能看到總分進度和目標試算。": "This course has no usable weights. Click Edit grades to enter them and see your progress and the target calculator.",
    "編輯成績": "Edit grades",
    "成績已儲存。": "Grades saved.",
    "自己新增": "Added by you",
    "學校：": "School: ",
    "改回學校的": "Use the school's",
    "全部改回學校的": "Use the school's for all",
    "＋ 新增項目": "+ Add item",
    "項目名稱": "Item name",
    "項目名稱，例如期末報告": "Item name, such as Final report",
    "新項目": "New item",
    "比重合計 {value}%": "Weights add up to {value}%",
    "比重合計 {value}%，超過 100% 了": "Weights add up to {value}%. That is more than 100%",
    "成績請填數字，例如 83 或 43/50。": "Enter the grade as a number, such as 83 or 43/50.",
    "：學校的成績已更新為 {school}，你填的是 {mine}。": ": the school's grade is now {school}, and you entered {mine}.",
    "改用學校的": "Use the school's",
    "保留我填的": "Keep mine",
    "自己改的成績，學校是": "Changed by you, the school has",
    "還沒有成績": "No grade yet",
    "沒有寫滿分的成績，計算時當成滿分 100。": "Grades without a maximum score are treated as out of 100.",
    "成績明細": "Grade details", "項": "items",
    "已拿到": "Earned", "已失去": "Lost", "還沒公布": "Not published yet", "還沒公布或不是數字": "Not published or not a number",
    "目標": "Target", "目標總分": "Target total",
    "還沒公布的成績，平均要 {needed} 分": "Your unpublished grades need to average {needed}",
    "這些成績佔總分 {weight}%，還要再拿 {points} 分，總分才會到 {target} 分。": "They make up {weight}% of the total. You need {points} more points to reach {target}.",
    "拿不到 {target} 分，剩下的全部滿分，總分最高是 {best} 分": "{target} is out of reach. Full marks on everything left would give {best}",
    "目標試算假設整學期的比重加起來是 100%，沒有計入加分或調分。": "The target assumes all weights add up to 100% and ignores bonus points or curves.",
    "還沒有成績的課程": "Courses without grades yet",
    "老師還沒公布成績。": "No grades have been published.",
    "成績頁上還沒有成績。": "The grade page has no grades yet.",
    "學校網站沒有開放這門課的成績頁。": "The school site does not open this course's grade page.",
    "這次沒有讀到成績頁，下次同步會再試。": "The grade page could not be read this time. The next sync will try again.",
    "還沒檢查過成績頁，請按「更新課程」。": "The grade page has not been checked yet. Click Refresh courses.",
    "這次沒有讀到成績頁，以下是之前抓到的成績。": "The grade page could not be read this time. These are the grades read earlier.",
    "學校網站目前沒有顯示這門課的成績頁，以下是之前抓到的成績。": "The school site is not showing this course's grades right now. These are the grades read earlier.",
    "這裡的計算只供參考，學期成績以學校公布的為準。停用的課程不會列出。": "These figures are estimates; your final grade is the one the school publishes. Disabled courses are not listed.",
}


def normalize_locale(locale: str | None) -> str:
    return locale if locale in SUPPORTED_LOCALES else "zh-Hant"


def translator(locale: str | None):
    selected = normalize_locale(locale)

    def translate(text: str) -> str:
        return EN.get(text, text) if selected == "en" else text

    return translate


def localized_course_name(name: str | None, locale: str | None, course_code: str | None = None) -> str:
    """Return only the course name for the selected interface language."""
    if not name:
        return ""

    value = " ".join(str(name).split()).strip()
    if course_code:
        flexible_code = r"\s*".join(re.escape(character) for character in course_code)
        value = re.sub(rf"(?:\s*[_\-–—]\s*)?{flexible_code}(?:-\d{{1,2}})?\s*$", "", value, flags=re.IGNORECASE)
        value = re.sub(rf"^{flexible_code}(?:-\d{{1,2}})?(?:\s*[_\-–—]\s*)?", "", value, flags=re.IGNORECASE)
    else:
        # Older records may not have a separately stored code yet, while their
        # imported title still carries one after an underscore.
        value = re.sub(r"\s*_\s*(?:\d{5}\s*)?[A-Za-z]{2,6}\s*\d{3,6}(?:-\d{1,2})?\s*$", "", value)

    value = value.strip(" _-–—")
    han_positions = [match.start() for match in re.finditer(r"[\u3400-\u9fff]", value)]
    if not han_positions:
        return value

    english = re.search(r"[A-Za-z]", value[han_positions[-1] + 1 :])
    if not english:
        return value

    boundary = han_positions[-1] + 1 + english.start()
    chinese_name = value[:boundary].strip(" _-–—")
    english_name = value[boundary:].strip(" _-–—")
    if len(english_name) <= 2:
        return value
    return english_name if normalize_locale(locale) == "en" and english_name else chinese_name
