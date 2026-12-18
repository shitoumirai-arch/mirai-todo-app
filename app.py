import datetime
import calendar
import re
import uuid
import pandas as pd
import streamlit as st
import gspread
import jpholiday
from google.oauth2.service_account import Credentials

st.set_page_config(page_title="MIRAI ToDo管理", layout="wide")

st.markdown(
    """
    <style>
    .block-container {
        padding-top: 1.5rem;
        padding-bottom: 1.5rem;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

COLUMNS = [
    "id",
    "title",
    "planned_date",
    "due_date",
    "category",
    "priority",
    "status",
    "repeat_rule",
    "is_progress_task",
    "updated_at",
]

STATUS_OPTIONS = [
    "未完了",
    "10％",
    "20％",
    "30％",
    "40％",
    "50％",
    "60％",
    "70％",
    "80％",
    "90％",
    "完了",
]

PRIORITY_OPTIONS = ["高", "中", "－"]

# なし・毎日・毎週・毎月・毎月1日～毎月31日
REPEAT_OPTIONS = ["なし", "毎日", "毎週", "毎月"] + [f"毎月{d}日" for d in range(1, 32)]

REPEAT_TO_JP = {
    "none": "なし",
    "daily": "毎日",
    "weekly": "毎週",
    "monthly": "毎月",
    "monthly_end": "毎月31日",
    "月末": "毎月31日",
    "": "なし",
}
for d in range(1, 32):
    REPEAT_TO_JP[f"monthly_day:{d}"] = f"毎月{d}日"

PROGRESS_TO_JP = {
    "TRUE": "対象",
    "true": "対象",
    "True": "対象",
    "FALSE": "対象外",
    "false": "対象外",
    "False": "対象外",
    "": "対象外",
}


def normalize_repeat_jp(val: str) -> str:
    s = str(val).strip()
    return REPEAT_TO_JP.get(s, s if s in REPEAT_OPTIONS else "なし")


def normalize_progress_jp(val: str) -> str:
    s = str(val).strip()
    return PROGRESS_TO_JP.get(s, s if s in ["対象", "対象外"] else "対象外")


def add_months_safe(date_str: str, months: int, fixed_day: int | None = None) -> str:
    if not date_str:
        return ""
    try:
        dt = datetime.datetime.strptime(date_str.strip(), "%Y/%m/%d").date()
    except ValueError:
        return date_str
    year = dt.year + (dt.month - 1 + months) // 12
    month = (dt.month - 1 + months) % 12 + 1
    max_day = calendar.monthrange(year, month)[1]
    target_day = min(fixed_day if fixed_day is not None else dt.day, max_day)
    return datetime.date(year, month, target_day).strftime("%Y/%m/%d")


def add_days_safe(date_str: str, days: int) -> str:
    if not date_str:
        return ""
    try:
        dt = datetime.datetime.strptime(date_str.strip(), "%Y/%m/%d").date()
        return (dt + datetime.timedelta(days=days)).strftime("%Y/%m/%d")
    except ValueError:
        return date_str


def add_business_days_safe(date_str: str, days: int = 1) -> str:
    """土日・日本の祝日をスキップして次の平日（営業日）を返す"""
    if not date_str:
        return ""
    try:
        dt = datetime.datetime.strptime(date_str.strip(), "%Y/%m/%d").date()
    except ValueError:
        return date_str
    added = 0
    while added < days:
        dt += datetime.timedelta(days=1)
        if dt.weekday() < 5 and not jpholiday.is_holiday(dt):
            added += 1
    return dt.strftime("%Y/%m/%d")


def generate_next_task(row: pd.Series) -> dict | None:
    rule = normalize_repeat_jp(row.get("repeat_rule", "なし"))
    if not rule or rule == "なし":
        return None

    now_str = datetime.datetime.now().strftime("%Y/%m/%d %H:%M")
    new_id = f"TD-{uuid.uuid4().hex[:6].upper()}"

    if rule == "毎日":
        next_planned = add_business_days_safe(str(row.get("planned_date", "")), 1)
        next_due = add_business_days_safe(str(row.get("due_date", "")), 1)
    elif rule == "毎週":
        next_planned = add_days_safe(str(row.get("planned_date", "")), 7)
        next_due = add_days_safe(str(row.get("due_date", "")), 7)
    elif rule == "毎月":
        next_planned = add_months_safe(str(row.get("planned_date", "")), 1)
        next_due = add_months_safe(str(row.get("due_date", "")), 1)
    else:
        m = re.fullmatch(r"毎月(\d{1,2})日", rule)
        if m:
            day_num = int(m.group(1))
            next_planned = add_months_safe(str(row.get("planned_date", "")), 1, fixed_day=day_num)
            next_due = add_months_safe(str(row.get("due_date", "")), 1, fixed_day=day_num)
        else:
            return None

    return {
        "id": new_id,
        "title": row["title"],
        "planned_date": next_planned,
        "due_date": next_due,
        "category": row.get("category", "通常"),
        "priority": row.get("priority", "－"),
        "status": "未完了",
        "repeat_rule": rule,
        "is_progress_task": "対象外",
        "updated_at": now_str,
    }


def sort_by_due_date(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    temp = df.copy()
    temp["_due_sort"] = temp["due_date"].apply(lambda x: x.strip() if str(x).strip() else "9999/12/31")
    temp["_plan_sort"] = temp["planned_date"].apply(lambda x: x.strip() if str(x).strip() else "9999/12/31")
    temp = temp.sort_values(by=["_due_sort", "_plan_sort", "id"], ascending=[True, True, True])
    return temp.drop(columns=["_due_sort", "_plan_sort"]).reset_index(drop=True)


@st.cache_resource
def get_worksheet():
    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]
    creds_dict = dict(st.secrets["gcp_service_account"])
    creds = Credentials.from_service_account_info(creds_dict, scopes=scopes)
    client = gspread.authorize(creds)
    sheet_id = st.secrets["spreadsheet"]["id"]
    sheet_name = st.secrets["spreadsheet"].get("worksheet", "todos")
    return client.open_by_key(sheet_id).worksheet(sheet_name)


def load_data(ws) -> pd.DataFrame:
    records = ws.get_all_records()
    if not records:
        return pd.DataFrame(columns=COLUMNS)
    df = pd.DataFrame(records)
    for col in COLUMNS:
        if col not in df.columns:
            df[col] = ""
    df = df[COLUMNS].astype(str)
    df["repeat_rule"] = df["repeat_rule"].apply(normalize_repeat_jp)
    df["is_progress_task"] = df["is_progress_task"].apply(normalize_progress_jp)
    return sort_by_due_date(df)


def save_data(ws, df: pd.DataFrame):
    sorted_df = sort_by_due_date(df[COLUMNS].fillna(""))
    values = [COLUMNS] + sorted_df.values.tolist()
    ws.clear()
    ws.update(values)
    st.cache_data.clear()


st.title("ToDoリスト（Googleスプレッドシート連携・繰り返し対応）")

try:
    ws = get_worksheet()
except Exception as e:
    st.error("Googleスプレッドシート接続設定（st.secrets）を確認してください。")
    st.caption(f"詳細: {e}")
    st.stop()

df = load_data(ws)

# サイドバー：フィルター・新規追加
with st.sidebar:
    st.header("表示フィルター")
    view_mode = st.radio("完了状態", ["未完了（進行中含む）", "完了のみ", "すべて"])
    show_progress = st.checkbox("進捗管理表タスクを表示", value=True)
    date_filter = st.selectbox(
        "期限・予定フィルター",
        ["すべて", "期限遅れ（今日より前）", "今日まで", "高優先度のみ"],
    )
    keyword = st.text_input("キーワード検索（関与先・業務名）")

    st.divider()
    st.header("新規ToDo登録")
    with st.form("add_todo_form", clear_on_submit=True):
        new_title = st.text_input("タイトル *")
        col_p, col_d = st.columns(2)
        with col_p:
            new_planned = st.date_input(
                "予定日",
                value=datetime.date.today(),
                format="YYYY/MM/DD",
            )
        with col_d:
            new_due = st.date_input(
                "期限（任意）",
                value=None,
                format="YYYY/MM/DD",
            )
        col_pr, col_rp = st.columns(2)
        with col_pr:
            new_priority = st.selectbox("優先度", PRIORITY_OPTIONS, index=2)
        with col_rp:
            new_repeat = st.selectbox("繰り返し", REPEAT_OPTIONS, index=0)
        submitted = st.form_submit_button("登録する")
        if submitted and new_title.strip():
            now_str = datetime.datetime.now().strftime("%Y/%m/%d %H:%M")
            planned_str = new_planned.strftime("%Y/%m/%d") if new_planned else ""
            due_str = new_due.strftime("%Y/%m/%d") if new_due else ""
            new_row = pd.DataFrame(
                [
                    {
                        "id": f"TD-{uuid.uuid4().hex[:6].upper()}",
                        "title": new_title.strip(),
                        "planned_date": planned_str,
                        "due_date": due_str,
                        "category": "通常",
                        "priority": new_priority,
                        "status": "未完了",
                        "repeat_rule": new_repeat,
                        "is_progress_task": "対象外",
                        "updated_at": now_str,
                    }
                ]
            )
            updated_df = pd.concat([new_row, df], ignore_index=True)
            save_data(ws, updated_df)
            st.toast("新規ToDoを登録しました", icon="✅")
            st.rerun()

# フィルタリング
filtered = df.copy()
if view_mode == "未完了（進行中含む）":
    filtered = filtered[filtered["status"] != "完了"]
elif view_mode == "完了のみ":
    filtered = filtered[filtered["status"] == "完了"]

if not show_progress:
    filtered = filtered[filtered["is_progress_task"] != "対象"]

today_str = datetime.date.today().strftime("%Y/%m/%d")
if date_filter == "期限遅れ（今日より前）":
    filtered = filtered[(filtered["due_date"] != "") & (filtered["due_date"] < today_str)]
elif date_filter == "今日まで":
    filtered = filtered[(filtered["due_date"] != "") & (filtered["due_date"] <= today_str)]
elif date_filter == "高優先度のみ":
    filtered = filtered[filtered["priority"] == "高"]

if keyword.strip():
    filtered = filtered[filtered["title"].str.contains(keyword.strip(), case=False, na=False)]

filtered = sort_by_due_date(filtered)

overdue_count = len(
    filtered[
        (filtered["status"] != "完了")
        & (filtered["due_date"].str.strip() != "")
        & (filtered["due_date"].str.strip() < today_str)
    ]
)
st.caption(
    f"表示件数：{len(filtered)} 件 ／ 全登録件数：{len(df)} 件"
    + (f"（⚠️ 期限切れ：{overdue_count} 件）" if overdue_count > 0 else "")
    + " ｜ 💡 左端「完了」チェックで即保存＆リストから消去"
)

# 左端に「完了」チェックボックス列を追加
display_df = filtered.copy()
display_df.insert(0, "is_done", display_df["status"] == "完了")


def highlight_rows(row: pd.Series):
    due = str(row.get("due_date", "")).strip()
    status = str(row.get("status", "")).strip()
    priority = str(row.get("priority", "")).strip()

    if status == "完了" or bool(row.get("is_done", False)):
        return [""] * len(row)

    # 1. 期限切れ（赤系）
    if due != "" and due < today_str:
        style = "background-color: #ffe6e6; color: #990000;"
    # 2. 優先度「高」（オレンジ系）
    elif priority == "高":
        style = "background-color: #fff0e6; color: #993300;"
    # 3. 優先度「中」（黄色系）
    elif priority == "中":
        style = "background-color: #fffbe6; color: #664d00;"
    # 4. 優先度「－」（ブルーグレー系）
    else:
        style = "background-color: #f1f5f9; color: #334155;"

    return [style] * len(row)


styled_filtered = display_df.style.apply(highlight_rows, axis=1)

# 15行分（height=565）をスクロールなしで表示
edited_df = st.data_editor(
    styled_filtered,
    height=565,
    column_config={
        "is_done": st.column_config.CheckboxColumn("完了", default=False, width="small"),
        "id": st.column_config.TextColumn("ID", disabled=True, width="small"),
        "title": st.column_config.TextColumn("タイトル", width="large"),
        "planned_date": st.column_config.TextColumn("予定日", width="small"),
        "due_date": st.column_config.TextColumn("期限", width="small"),
        "category": st.column_config.TextColumn("種別", width="small"),
        "priority": st.column_config.SelectboxColumn("優先度", options=PRIORITY_OPTIONS, width="small"),
        "status": st.column_config.SelectboxColumn("状態", options=STATUS_OPTIONS, width="small"),
        "repeat_rule": st.column_config.SelectboxColumn("繰り返し", options=REPEAT_OPTIONS, width="small"),
        "is_progress_task": st.column_config.TextColumn("進捗連動", disabled=True, width="small"),
        "updated_at": st.column_config.TextColumn("更新日時", disabled=True, width="medium"),
    },
    hide_index=True,
    num_rows="dynamic",
    use_container_width=True,
)


def commit_changes(base_df: pd.DataFrame, current_filtered: pd.DataFrame, edited: pd.DataFrame):
    now_str = datetime.datetime.now().strftime("%Y/%m/%d %H:%M")
    merged = base_df.set_index("id")
    spawned_rows = []

    # 画面上で削除された行を検知して反映
    edited_ids = set(edited["id"].dropna().astype(str))
    original_filtered_ids = set(current_filtered["id"].dropna().astype(str))
    deleted_ids = original_filtered_ids - edited_ids
    if deleted_ids:
        merged = merged.drop(index=list(deleted_ids), errors="ignore")

    for _, row in edited.iterrows():
        tid = str(row.get("id", "")).strip()
        if not tid or tid == "None":
            tid = f"TD-{uuid.uuid4().hex[:6].upper()}"
            prev_status = "未完了"
        else:
            prev_status = merged.loc[tid, "status"] if tid in merged.index else "未完了"

        # 「完了」チェックボックスにチェックが入った場合は状態を「完了」にする
        is_done_checked = bool(row.get("is_done", False))
        new_status = "完了" if is_done_checked else row["status"]
        # チェックを外して未完了に戻した場合の対応
        if not is_done_checked and prev_status == "完了" and new_status == "完了":
            new_status = "未完了"

        row_dict = {col: row[col] for col in COLUMNS}
        row_dict["id"] = tid
        row_dict["status"] = new_status
        row_dict["updated_at"] = now_str
        merged.loc[tid] = row_dict

        # 未完了→完了になったタイミングで繰り返しタスクを自動生成
        if prev_status != "完了" and new_status == "完了":
            next_task = generate_next_task(row)
            if next_task:
                spawned_rows.append(next_task)

    result_df = merged.reset_index()
    if spawned_rows:
        spawn_df = pd.DataFrame(spawned_rows)
        result_df = pd.concat([spawn_df, result_df], ignore_index=True)

    save_data(ws, result_df)
    return len(spawned_rows)


# 「完了」チェックボックスが切り替えられたか、または「状態」が「完了」に変更されたかを自動検知
initial_done_series = display_df["is_done"].reset_index(drop=True)
edited_done_series = edited_df["is_done"].fillna(False).astype(bool).reset_index(drop=True)

has_done_toggle = (
    len(initial_done_series) == len(edited_done_series)
    and not initial_done_series.equals(edited_done_series)
)

has_status_completed = (
    len(display_df) == len(edited_df)
    and (
        (display_df["status"].reset_index(drop=True) != "完了")
        & (edited_df["status"].reset_index(drop=True) == "完了")
    ).any()
)

if has_done_toggle or has_status_completed:
    spawn_count = commit_changes(df, filtered, edited_df)
    if spawn_count > 0:
        st.toast(f"完了保存＆繰り返しタスクを {spawn_count} 件生成しました", icon="🔄")
    else:
        st.toast("タスクを完了し、リストから消去しました", icon="✅")
    st.rerun()

if st.button("タイトル・日付・繰り返し等の編集を保存", type="primary"):
    spawn_count = commit_changes(df, filtered, edited_df)
    if spawn_count > 0:
        st.success(f"保存完了！繰り返しタスクを {spawn_count} 件、次回日程で自動生成しました。")
    else:
        st.success("編集内容を保存しました！")
    st.rerun()
