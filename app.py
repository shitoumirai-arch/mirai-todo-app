import datetime
import calendar
import uuid
import pandas as pd
import streamlit as st
import gspread
from google.oauth2.service_account import Credentials

st.set_page_config(page_title="MIRAI ToDo管理", layout="wide")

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
REPEAT_OPTIONS = ["none", "weekly", "monthly", "monthly_day:15"]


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
    target_day = min(fixed_day if fixed_day else dt.day, max_day)
    return datetime.date(year, month, target_day).strftime("%Y/%m/%d")


def add_days_safe(date_str: str, days: int) -> str:
    if not date_str:
        return ""
    try:
        dt = datetime.datetime.strptime(date_str.strip(), "%Y/%m/%d").date()
        return (dt + datetime.timedelta(days=days)).strftime("%Y/%m/%d")
    except ValueError:
        return date_str


def generate_next_task(row: pd.Series) -> dict | None:
    rule = str(row.get("repeat_rule", "none")).strip()
    if not rule or rule == "none":
        return None

    now_str = datetime.datetime.now().strftime("%Y/%m/%d %H:%M")
    new_id = f"TD-{uuid.uuid4().hex[:6].upper()}"

    if rule == "weekly":
        next_planned = add_days_safe(str(row.get("planned_date", "")), 7)
        next_due = add_days_safe(str(row.get("due_date", "")), 7)
    elif rule == "monthly":
        next_planned = add_months_safe(str(row.get("planned_date", "")), 1)
        next_due = add_months_safe(str(row.get("due_date", "")), 1)
    elif rule.startswith("monthly_day:"):
        day_num = int(rule.split(":")[1])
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
        "is_progress_task": "FALSE",
        "updated_at": now_str,
    }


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
    return df[COLUMNS].astype(str)


def save_data(ws, df: pd.DataFrame):
    clean_df = df[COLUMNS].fillna("")
    values = [COLUMNS] + clean_df.values.tolist()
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
            new_planned = st.text_input("予定日 (YYYY/MM/DD)", value=datetime.date.today().strftime("%Y/%m/%d"))
        with col_d:
            new_due = st.text_input("期限 (YYYY/MM/DD)", value="")
        col_pr, col_rp = st.columns(2)
        with col_pr:
            new_priority = st.selectbox("優先度", PRIORITY_OPTIONS, index=2)
        with col_rp:
            new_repeat = st.selectbox("繰り返し", REPEAT_OPTIONS, index=0)
        submitted = st.form_submit_button("登録する")
        if submitted and new_title.strip():
            now_str = datetime.datetime.now().strftime("%Y/%m/%d %H:%M")
            new_row = pd.DataFrame(
                [
                    {
                        "id": f"TD-{uuid.uuid4().hex[:6].upper()}",
                        "title": new_title.strip(),
                        "planned_date": new_planned.strip(),
                        "due_date": new_due.strip(),
                        "category": "通常",
                        "priority": new_priority,
                        "status": "未完了",
                        "repeat_rule": new_repeat,
                        "is_progress_task": "FALSE",
                        "updated_at": now_str,
                    }
                ]
            )
            updated_df = pd.concat([new_row, df], ignore_index=True)
            save_data(ws, updated_df)
            st.success("追加しました")
            st.rerun()

# フィルタリング
filtered = df.copy()
if view_mode == "未完了（進行中含む）":
    filtered = filtered[filtered["status"] != "完了"]
elif view_mode == "完了のみ":
    filtered = filtered[filtered["status"] == "完了"]

if not show_progress:
    filtered = filtered[filtered["is_progress_task"].str.upper() != "TRUE"]

today_str = datetime.date.today().strftime("%Y/%m/%d")
if date_filter == "期限遅れ（今日より前）":
    filtered = filtered[(filtered["due_date"] != "") & (filtered["due_date"] < today_str)]
elif date_filter == "今日まで":
    filtered = filtered[(filtered["due_date"] != "") & (filtered["due_date"] <= today_str)]
elif date_filter == "高優先度のみ":
    filtered = filtered[filtered["priority"] == "高"]

if keyword.strip():
    filtered = filtered[filtered["title"].str.contains(keyword.strip(), case=False, na=False)]

st.caption(f"表示件数：{len(filtered)} 件 ／ 全登録件数：{len(df)} 件")

edited_df = st.data_editor(
    filtered,
    column_config={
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

if st.button("変更をGoogleスプレッドシートに保存（繰り返し自動生成）", type="primary"):
    now_str = datetime.datetime.now().strftime("%Y/%m/%d %H:%M")
    merged = df.set_index("id")
    spawned_rows = []

    for _, row in edited_df.iterrows():
        tid = row["id"]
        prev_status = merged.loc[tid, "status"] if tid in merged.index else "未完了"
        new_status = row["status"]

        row_dict = row.to_dict()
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
    if spawned_rows:
        st.success(f"保存完了！繰り返しタスクを {len(spawned_rows)} 件、次回日程で自動生成しました。")
    else:
        st.success("保存完了！")
    st.rerun()
