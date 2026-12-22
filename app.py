import streamlit as st
import gspread
from google.oauth2.service_account import Credentials
import pandas as pd
import requests
import base64
import datetime
import uuid
import re
import time
import io
import gc
import html

# ==========================================
# 1. 전역 설정 및 상태 초기화
# ==========================================
st.set_page_config(
    page_title="슈팅스타 통합관리",
    page_icon="🌱",
    layout="wide",
    initial_sidebar_state="collapsed",
)


def get_secret_safe(key: str, default: str = "") -> str:
    try:
        if key in st.secrets:
            val = st.secrets[key]
            return str(val).strip() if val is not None else default
    except Exception:
        pass
    return default


YEAR_CONFIG = {
    "2026": {
        "label": "2026년",
        "sheet_id": get_secret_safe("SHEET_ID_2026", "1UfoeHFWPoJ3bnkjLJyIwEIURyeKa82i7SrMXK35tq3Q"),
        "start_date": datetime.date(2026, 1, 4),
    },
    "2027": {
        "label": "2027년",
        "sheet_id": get_secret_safe("SHEET_ID_2027", "1F9AGqp9vc6HDl9F-4X-sInmL0_shZWsn9NDpaAFecNw"),
        "start_date": datetime.date(2027, 1, 3),
    },
}

INACTIVE_REASONS = ["이사", "졸업", "안나옴", "타교회", "기타"]
INACTIVE_STATUS_ALL = set(INACTIVE_REASONS + ["비활성"])
STAFF_POSITIONS = ["없음", "부장", "부감", "총무", "회계", "서기", "찬양", "미디어"]

STUDENT_CLASS_TEMPLATES = [
    "1-1", "1-2", "1-3", "1-4",
    "2-1", "2-2", "2-3", "2-4",
    "3-1", "3-2", "3-3", "3-4",
    "1학년", "2학년", "3학년",
]
DEFAULT_CLASS_TEMPLATES = STUDENT_CLASS_TEMPLATES + ["선생님", "교역자"]

ROSTER_2027_HEADERS = [
    "학생ID", "학년(담임)", "이름", "사진", "생년월일", "구분", "직책", "담당반",
    "등록일", "변동일", "학교", "부모(아빠/엄마)", "연락처", "주소", "비고1", "비고2",
]

COMMON_MENUS = [
    "🏫 반", "✅ 출석", "📋 교적부 관리",
    "🌱 새친구", "🎂 생일", "🙏 기도순서",
    "📝 주보", "⚙️ 행사", "📊 통계",
]
FINANCE_MENU_LIST = ["🧾 비용집행관리", "💰 교사 회비 사용내역"]
FINANCE_MENUS = set(FINANCE_MENU_LIST)

MENU_SHORT_LABELS = {
    "🏫 반": "🏫 반", "✅ 출석": "✅ 출석", "📋 교적부 관리": "📋 교적부",
    "🌱 새친구": "🌱 새친구", "🎂 생일": "🎂 생일", "🙏 기도순서": "🙏 기도",
    "📝 주보": "📝 주보", "⚙️ 행사": "⚙️ 행사", "📊 통계": "📊 통계",
    "🧾 비용집행관리": "🧾 비용집행관리", "💰 교사 회비 사용내역": "💰 교사 회비장부",
}


def calc_current_week_num(base_start_date: datetime.date) -> int:
    return max(1, min(52, ((datetime.date.today() - base_start_date).days // 7) + 1))


# 저장 후 탭 이동 및 첨부파일 초기화 (위젯 생성 전 처리)
if "_pending_sub" in st.session_state:
    _sk, _sv = st.session_state.pop("_pending_sub")
    st.session_state[_sk] = _sv
    st.session_state[f"{_sk}_radio"] = _sv

if "_pending_media_reset" in st.session_state:
    for _rk in st.session_state.pop("_pending_media_reset"):
        st.session_state.pop(f"_staged_{_rk}", None)
        st.session_state[f"_upver_{_rk}"] = st.session_state.get(f"_upver_{_rk}", 0) + 1
        st.session_state[f"_camtog_{_rk}"] = False

for _k, _dv in [
    ("selected_year", "2027"),
    ("base_font_size", 15.5),
    ("pc_grid_cols", 5),
    ("authenticated", False),
    ("user_role_level", "guest"),
    ("current_menu", "🏫 반"),
    ("last_sync_time", datetime.datetime.now().strftime("%H:%M:%S")),
    ("att_focus_class", "전체보기"),
    ("m_sub", "👀 전체보기"),
    ("p_sub", "👀 보기"),
    ("e_sub", "📂 보기 및 PDF"),
    ("rcpt_sub", "👀 조회"),
    ("dues_sub", "👀 전체 조회"),
    ("dues_reg_sub", "📥 입금 등록"),
]:
    if _k not in st.session_state:
        st.session_state[_k] = _dv

if "selected_bulletin_week" not in st.session_state:
    st.session_state["selected_bulletin_week"] = calc_current_week_num(
        YEAR_CONFIG[st.session_state["selected_year"]]["start_date"]
    )


def select_year_callback(year_str: str):
    if st.session_state.get("selected_year") != year_str:
        st.session_state["selected_year"] = year_str
        st.session_state["selected_bulletin_week"] = calc_current_week_num(YEAR_CONFIG[year_str]["start_date"])
        st.session_state["last_sync_time"] = datetime.datetime.now().strftime("%H:%M:%S")
        st.cache_data.clear()


def render_year_switcher(prefix: str = ""):
    cur_y = st.session_state["selected_year"]
    c26, c27 = st.columns(2, gap="small")
    c26.button("2026년", key=f"{prefix}_y26", use_container_width=True, type="primary" if cur_y == "2026" else "secondary", on_click=select_year_callback, args=("2026",))
    c27.button("2027년", key=f"{prefix}_y27", use_container_width=True, type="primary" if cur_y == "2027" else "secondary", on_click=select_year_callback, args=("2027",))


def render_sub_radio(state_key: str, options: list) -> str:
    cur_val = st.session_state.get(state_key, options[0])
    if cur_val not in options:
        cur_val = options[0]
        st.session_state[state_key] = cur_val
    r_key = f"{state_key}_radio"
    if r_key not in st.session_state or st.session_state[r_key] not in options:
        st.session_state[r_key] = cur_val
    chosen = st.radio("메뉴", options, horizontal=True, label_visibility="collapsed", key=r_key)
    st.session_state[state_key] = chosen
    return chosen


current_year = st.session_state["selected_year"]
ACTIVE_SHEET_ID = YEAR_CONFIG[current_year]["sheet_id"]
start_date = YEAR_CONFIG[current_year]["start_date"]
font_px = float(st.session_state["base_font_size"])

st.markdown('<div id="top-anchor"></div><a href="#top-anchor" class="fab-button" aria-label="맨 위로">⬆</a>', unsafe_allow_html=True)
st.html(
    """<script>
    try {
        const d = window.parent.document;
        let m = d.querySelector('meta[name="viewport"]');
        if (!m) { m = d.createElement('meta'); m.name = 'viewport'; d.head.appendChild(m); }
        m.content = 'width=device-width, initial-scale=1.0, maximum-scale=5.0, user-scalable=yes';
    } catch (e) {}
    </script>"""
)

# ==========================================
# 글로벌 CSS
# ==========================================
st.markdown(
    f"""
    <style>
    header[data-testid="stHeader"], div[data-testid="stToolbar"], div[data-testid="stDecoration"],
    div[data-testid="stStatusWidget"], div[data-testid="stAppDeployButton"], #MainMenu, footer,
    .stDeployButton, div[class*="viewerBadge"], div[class*="StatusWidget"], div[class*="profileContainer"],
    div[data-testid="manage-app-button"], button[kind="manageApp"], footer a, header a,
    section[data-testid="stSidebar"], button[data-testid="collapsedControl"] {{
        display: none !important; visibility: hidden !important; height: 0 !important; margin: 0 !important; padding: 0 !important;
    }}
    div[data-testid="stElementContainer"]:has(.top-nav-marker), div[data-testid="stElementContainer"]:has(.class-group-box),
    div[data-testid="stElementContainer"]:has(.compact-member-card), div.element-container:has(.top-nav-marker),
    div.element-container:has(.class-group-box), div.element-container:has(.compact-member-card) {{
        display: none !important; height: 0 !important; margin: 0 !important; padding: 0 !important;
    }}
    section.main, div[data-testid="stAppViewContainer"] {{ overflow-x: hidden !important; }}
    .block-container, div[data-testid="stAppViewBlockContainer"] {{ padding: 0.35rem 0.6rem 4.2rem 0.6rem !important; max-width: 100% !important; }}
    html {{ font-size: {font_px:.1f}px !important; scroll-behavior: smooth; }}
    body, p, div, span, label, li {{ font-size: 1rem; }}
    button, input, select, textarea, div[data-testid="stToggle"] {{ touch-action: manipulation !important; }}
    input[type="text"], input[type="password"], input[type="number"], textarea, div[data-baseweb="select"] {{
        min-height: 40px !important; border-radius: 9px !important; font-size: 0.94rem !important;
    }}
    button {{ min-height: 36px !important; border-radius: 9px !important; font-weight: 700 !important; }}

    /* 상단 메뉴바 */
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.top-nav-marker) {{
        background: linear-gradient(180deg, #eff6ff 0%, #f8fbff 100%) !important;
        border: 1.5px solid #bfdbfe !important; border-radius: 14px !important;
        padding: 8px 9px !important; margin-bottom: 10px !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.top-nav-marker) div[data-testid="stHorizontalBlock"] {{
        display: flex !important; flex-direction: row !important; flex-wrap: nowrap !important; gap: 5px !important; align-items: center !important; margin-bottom: 5px !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.top-nav-marker) div[data-testid="stHorizontalBlock"] > div[data-testid="column"],
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.top-nav-marker) div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"] {{
        flex: 1 1 0 !important; min-width: 0 !important; width: auto !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.top-nav-marker) button {{
        min-height: 35px !important; height: 35px !important; padding: 2px 4px !important; border-radius: 9px !important; line-height: 1.1 !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.top-nav-marker) button p {{
        font-size: 0.87rem !important; white-space: nowrap !important; letter-spacing: -0.3px !important; margin: 0 !important;
    }}
    .top-brand-bar {{ display: flex; align-items: center; justify-content: space-between; margin-bottom: 6px; gap: 6px; }}
    .top-brand-title {{ font-size: 1.04rem; font-weight: 800; color: #0b4ea2; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
    .role-pill {{ font-size: 0.74rem; font-weight: 800; padding: 2px 9px; border-radius: 999px; white-space: nowrap; }}
    .role-admin {{ background: #dbeafe; color: #1d4ed8; border: 1px solid #93c5fd; }}
    .role-user {{ background: #e2e8f0; color: #334155; border: 1px solid #cbd5e1; }}
    .nav-section-divider {{
        font-size: 0.74rem; font-weight: 800; color: #475569; border-top: 1px dashed #cbd5e1;
        margin: 5px 0 4px 0; padding-top: 4px; display: flex; align-items: center; gap: 4px;
    }}
    .nav-section-divider.admin-div {{ color: #1d4ed8; border-top-color: #93c5fd; }}

    /* 요약 바 & 라디오 알약 */
    .summary-strip {{
        display: flex; flex-wrap: wrap; gap: 6px; background: #f8fafc; border: 1px solid #dce4ec;
        border-radius: 10px; padding: 6px 8px; margin-bottom: 8px; justify-content: space-between; align-items: center;
    }}
    .summary-chip {{
        flex: 1 1 auto; text-align: center; background: #fff; border: 1px solid #e2e8f0;
        border-radius: 8px; padding: 4px 6px; font-size: 0.84rem; line-height: 1.25; white-space: nowrap;
    }}
    .summary-chip b {{ color: #0366d6; font-size: 0.95rem; }}
    .summary-chip.highlight b {{ color: #d32f2f; }}
    div[role="radiogroup"] {{ display: flex !important; flex-wrap: wrap !important; gap: 6px !important; }}
    div[role="radiogroup"] > label {{
        background: #f1f5f9; border: 1px solid #cbd5e1; border-radius: 999px;
        padding: 4px 11px !important; margin: 0 !important; min-height: 34px; display: flex; align-items: center;
    }}
    .class-header {{
        background-color: #f1f8ff; padding: 7px 11px; border-radius: 8px; color: #0366d6;
        font-weight: 800; font-size: 1.02rem; margin: 2px 0 6px 0; border-left: 4px solid #0366d6;
    }}

    /* 개별 카드 (4~5열 PC 최적화 + 모바일 1열 자동 전환) */
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) {{
        padding: 5px 6px !important; border-radius: 11px !important; margin-bottom: 5px !important;
        border: 1px solid #dce4ec !important; background-color: #ffffff !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.homeroom-card):not(:has(.class-group-box)) {{
        background-color: #eff6ff !important; border: 1.5px solid #93c5fd !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.assist-card):not(:has(.class-group-box)) {{
        background-color: #ecfdf5 !important; border: 1.5px solid #6ee7b7 !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)):hover {{
        background-color: #f8fbff !important; border-color: #0366d6 !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) > div > div[data-testid="stVerticalBlock"] {{ gap: 0 !important; }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) div[data-testid="stHorizontalBlock"] {{
        display: flex !important; flex-direction: row !important; flex-wrap: nowrap !important; align-items: center !important; gap: 6px !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) div[data-testid="stHorizontalBlock"] > div[data-testid="column"]:nth-child(1),
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"]:nth-child(1) {{
        flex: 0 0 auto !important; min-width: 58px !important; width: auto !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) div[data-testid="stHorizontalBlock"] > div[data-testid="column"]:nth-child(2),
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"]:nth-child(2) {{
        flex: 1 1 auto !important; min-width: 0 !important; width: auto !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) div[data-testid="stHorizontalBlock"] > div[data-testid="column"]:nth-child(3),
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"]:nth-child(3) {{
        flex: 0 0 38px !important; min-width: 38px !important; width: 38px !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) div[data-testid="stButton"] {{
        width: 36px !important; display: flex !important; justify-content: center !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) button {{
        width: 36px !important; min-width: 36px !important; height: 36px !important; min-height: 36px !important;
        padding: 0 !important; display: flex !important; align-items: center !important; justify-content: center !important;
        overflow: visible !important; border-radius: 9px !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) button p {{
        margin: 0 !important; padding: 0 !important; font-size: 1.05rem !important; line-height: 1 !important; white-space: nowrap !important;
    }}

    /* 사각 프로필 사진 + 배지 */
    .member-photo-col {{ display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 3px; }}
    .simple-avatar {{
        width: 54px !important; height: 54px !important; min-width: 54px !important; min-height: 54px !important;
        border-radius: 9px !important; object-fit: cover !important; object-position: center 20% !important;
        display: block; flex-shrink: 0; border: 1px solid #e2e8f0; background-color: #f8fafc;
    }}
    .simple-avatar-icon {{
        width: 54px !important; height: 54px !important; min-width: 54px !important; min-height: 54px !important;
        border-radius: 9px !important; background-color: #eef6ff; border: 1px solid #dbeafe;
        display: flex; align-items: center; justify-content: center; font-size: 26px; flex-shrink: 0;
    }}
    .photo-under-badge {{
        display: inline-block; font-size: 0.7rem; font-weight: 800; color: #b91c1c;
        background-color: #fee2e2; border: 1px solid #fca5a5; border-radius: 5px;
        padding: 1px 5px; text-align: center; line-height: 1.2; white-space: nowrap !important;
        word-break: keep-all !important; width: max-content; min-width: 54px; box-sizing: border-box;
    }}
    .member-name-line {{
        display: flex; align-items: center; min-height: 54px; font-size: 0.98rem;
        line-height: 1.25; gap: 4px; flex-wrap: wrap; padding-left: 1px;
    }}
    .badge-hr {{ font-size: 0.72rem; font-weight: 800; background: #0366d6; color: #fff; padding: 1px 6px; border-radius: 999px; white-space: nowrap; }}
    .badge-sub {{ font-size: 0.72rem; font-weight: 800; background: #059669; color: #fff; padding: 1px 6px; border-radius: 999px; white-space: nowrap; }}
    .badge-pos {{ font-size: 0.72rem; font-weight: 800; background: #fef3c7; color: #b45309; border: 1px solid #fcd34d; padding: 1px 6px; border-radius: 999px; white-space: nowrap; }}
    .badge-cls {{ font-size: 0.72rem; font-weight: 800; background: #dbeafe; color: #1d4ed8; border: 1px solid #93c5fd; padding: 1px 6px; border-radius: 999px; white-space: nowrap; }}
    .badge-cls-sub {{ font-size: 0.72rem; font-weight: 800; background: #d1fae5; color: #047857; border: 1px solid #6ee7b7; padding: 1px 6px; border-radius: 999px; white-space: nowrap; }}

    div[data-testid="stVerticalBlockBorderWrapper"]:has(.attendance-card):not(:has(.class-group-box)) div[data-testid="stToggle"] {{
        padding: 0 !important; margin: 0 !important; min-height: 54px !important; display: flex; align-items: center;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.attendance-card):not(:has(.class-group-box)) div[data-testid="stToggle"] label p {{
        font-size: 0.96rem !important; font-weight: 800 !important; color: #111 !important;
    }}

    /* 미디어 & 첨부 확인 */
    .event-photo-grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 8px; width: 100%; margin-top: 8px; }}
    .event-photo-tile {{ display: block; width: 100%; aspect-ratio: 4 / 3; overflow: hidden; border-radius: 8px; border: 1px solid #e2e8f0; background: #f8fafc; }}
    .event-photo-tile img {{ width: 100%; height: 100%; object-fit: cover; display: block; }}
    .media-thumb {{ width: 100%; max-height: 260px; object-fit: contain; border-radius: 8px; background: #f8fafc; border: 1px solid #e2e8f0; }}
    .video-box {{ width: 100%; background: #000; border-radius: 10px; overflow: hidden; margin: 8px 0; }}
    .video-box iframe, .video-box video {{ width: 100%; height: 220px; max-height: 55vh; object-fit: contain; border: none; display: block; }}
    .staged-box {{ background: #ecfdf5; border: 1px solid #86efac; border-radius: 9px; padding: 6px 10px; font-size: 0.84rem; color: #166534; font-weight: 700; margin: 4px 0 8px 0; }}
    .fab-button {{
        position: fixed; bottom: 14px; right: 12px; width: 40px; height: 40px; display: flex; align-items: center; justify-content: center;
        background-color: rgba(3, 102, 214, 0.86); color: #fff !important; border-radius: 50%; text-decoration: none;
        font-weight: 800; font-size: 1.05rem; box-shadow: 0 3px 10px rgba(0,0,0,0.22); z-index: 999999;
    }}

    @media (max-width: 768px) {{
        html {{ font-size: {max(13.0, font_px - 0.8):.1f}px !important; }}
        .block-container, div[data-testid="stAppViewBlockContainer"] {{ padding: 0.3rem 0.4rem 4.2rem 0.4rem !important; }}
        div[data-testid="stVerticalBlockBorderWrapper"]:has(.top-nav-marker) {{ padding: 6px 6px !important; }}
        div[data-testid="stVerticalBlockBorderWrapper"]:has(.top-nav-marker) button {{ min-height: 34px !important; height: 34px !important; padding: 1px 2px !important; }}
        div[data-testid="stVerticalBlockBorderWrapper"]:has(.top-nav-marker) button p {{ font-size: 0.82rem !important; letter-spacing: -0.5px !important; }}
        .simple-avatar, .simple-avatar-icon {{ width: 62px !important; height: 62px !important; min-width: 62px !important; min-height: 62px !important; }}
        .member-name-line {{ min-height: 62px; font-size: 1.04rem; }}
        div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) div[data-testid="stHorizontalBlock"] > div[data-testid="column"]:nth-child(1),
        div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"]:nth-child(1) {{ min-width: 66px !important; }}
        div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) button {{ width: 42px !important; min-width: 42px !important; height: 42px !important; min-height: 42px !important; }}
        .event-photo-grid {{ grid-template-columns: repeat(2, 1fr); gap: 6px; }}
        div[role="dialog"] > div {{ padding: 0.85rem !important; max-width: 96vw !important; }}
    }}
    .top-nav-marker, .class-group-box, .compact-member-card, .attendance-card, .homeroom-card, .assist-card {{ display: none; }}
    </style>
    """,
    unsafe_allow_html=True,
)

# ==========================================
# 2. 로그인 제어
# ==========================================
admin_pwd = get_secret_safe("admin_password", "")
user_pwd = get_secret_safe("user_password", "")

if not st.session_state["authenticated"]:
    _, col2, _ = st.columns([1, 2, 1], gap="small")
    with col2:
        with st.container(border=True):
            st.markdown(f"<h2 style='text-align:center; color:#0366d6; margin-bottom:6px;'>🌱 {current_year} 슈팅스타 통합관리</h2>", unsafe_allow_html=True)
            render_year_switcher("login")
            st.markdown("<p style='text-align:center; color:gray; margin-top:10px;'>관리자 또는 일반사용자 비밀번호를 입력해주세요.</p>", unsafe_allow_html=True)
            pwd = st.text_input("비밀번호", type="password", placeholder="비밀번호 입력", label_visibility="collapsed")
            if st.button("🚀 접속하기", use_container_width=True, type="primary"):
                entered = pwd.strip()
                if admin_pwd and entered == admin_pwd:
                    st.session_state["authenticated"], st.session_state["user_role_level"] = True, "admin"
                    st.rerun()
                elif user_pwd and entered == user_pwd:
                    st.session_state["authenticated"], st.session_state["user_role_level"] = True, "user"
                    if st.session_state["current_menu"] in FINANCE_MENUS:
                        st.session_state["current_menu"] = "🏫 반"
                    st.rerun()
                else:
                    st.error("❌ 비밀번호가 일치하지 않습니다.")
    st.stop()

is_admin_user = st.session_state.get("user_role_level") == "admin"
GOOGLE_PROXY_URL = get_secret_safe("GOOGLE_PROXY_URL", "")
if not GOOGLE_PROXY_URL:
    st.error("Secrets에 GOOGLE_PROXY_URL 설정이 필요합니다.")
    st.stop()

# ==========================================
# 3. 공통 유틸리티, API 재시도, 담임·보조·직책 로직, 사진 첨부
# ==========================================
def switch_menu_callback(menu_name, class_filter=None):
    st.session_state["current_menu"] = "🏫 반" if (menu_name in FINANCE_MENUS and not is_admin_user) else menu_name
    if class_filter is not None:
        st.session_state["att_focus_class"] = class_filter


def safe_str(val):
    return "" if (pd.isna(val) or str(val).strip() in ["None", "nan", "NaT", ""]) else str(val).strip()


def esc(val) -> str:
    return html.escape(safe_str(val))


def format_api_error(err: Exception) -> str:
    st_code = getattr(getattr(err, "response", None), "status_code", None)
    msg_map = {
        429: "구글 시트 요청이 잠시 몰렸습니다(429). 10초 뒤 다시 시도해 주세요.",
        403: "구글 시트 편집 권한이 없습니다(403). 시트 [공유]에 서비스 계정 이메일을 '편집자'로 등록해 주세요.",
        404: "구글 시트를 찾을 수 없습니다(404). Secrets의 시트 ID를 확인해 주세요.",
        400: "구글 시트 범위 오류(400)입니다. [🔄 동기화] 후 다시 시도해 주세요.",
    }
    return msg_map.get(st_code, f"구글 시트 통신 오류({st_code or type(err).__name__}). 잠시 후 다시 시도해 주세요.")


def gs_retry(fn, *args, retries: int = 4, base_delay: float = 1.2, **kwargs):
    last_err = None
    for attempt in range(retries):
        try:
            return fn(*args, **kwargs)
        except gspread.exceptions.APIError as e:
            last_err = e
            code = getattr(getattr(e, "response", None), "status_code", None)
            if code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                time.sleep(base_delay * (2 ** attempt))
                continue
            if code == 401 and attempt == 0:
                init_connection.clear()
                get_worksheets_for_sheet.clear()
                time.sleep(base_delay)
                continue
            raise
        except Exception as e:
            last_err = e
            if attempt < retries - 1:
                time.sleep(base_delay)
                continue
            raise
    if last_err:
        raise last_err


def safe_get_headers(ws_target, fallback_headers=None) -> list:
    if ws_target is not None:
        try:
            vals = [str(h).strip() for h in gs_retry(ws_target.row_values, 1)]
            if vals:
                return vals
        except Exception:
            pass
    return [str(h).strip() for h in (fallback_headers or [])]


def ensure_sheet_cols(ws_target, min_col_count: int):
    if ws_target is not None:
        try:
            if ws_target.col_count < min_col_count:
                gs_retry(ws_target.add_cols, (min_col_count - ws_target.col_count) + 5)
        except Exception:
            pass


def chunked_update(worksheet, cells, chunk_size=150):
    if not cells or worksheet is None:
        return
    ensure_sheet_cols(worksheet, max(c.col for c in cells))
    for i in range(0, len(cells), chunk_size):
        gs_retry(worksheet.update_cells, cells[i : i + chunk_size])
        if i + chunk_size < len(cells):
            time.sleep(0.5)


def ensure_roster_columns(ws_target, actual_headers: list, needed_cols: list) -> list:
    missing = [col for col in needed_cols if col not in actual_headers]
    if missing and ws_target is not None:
        start_c = len(actual_headers) + 1
        ensure_sheet_cols(ws_target, start_c + len(missing))
        chunked_update(ws_target, [gspread.Cell(1, start_c + i, mc) for i, mc in enumerate(missing)])
        actual_headers.extend(missing)
    return actual_headers


def get_gubun_value(row) -> str:
    for col_name in ["구분", "학교상태", "상태"]:
        v = safe_str(row.get(col_name, ""))
        if v:
            return v
    return "학생"


def get_memo1(row) -> str:
    return safe_str(row.get("비고1", row.get("비고", "")))


def get_memo2(row) -> str:
    return safe_str(row.get("비고2", row.get("특이사항", "")))


def get_combined_memo(row) -> str:
    m1, m2 = get_memo1(row), get_memo2(row)
    return f"{m1} | {m2}" if (m1 and m2) else (m2 or m1)


def parse_int_safe(val):
    if pd.isna(val) or str(val).strip() == "":
        return 0
    cleaned = re.sub(r"[^0-9.-]", "", str(val))
    try:
        return int(float(cleaned)) if cleaned not in ("", "-", ".", "-.") else 0
    except Exception:
        return 0


def format_won(val):
    return f"{parse_int_safe(val):,}원"


def parse_date_safe(date_str):
    s = safe_str(date_str)
    if not s:
        return datetime.date.today()
    try:
        c = s.replace(" ", "").rstrip(".").replace(".", "-").replace("/", "-")[:10]
        if len(c) == 8 and c.count("-") == 2 and len(c.split("-")[0]) == 2:
            c = "20" + c
        return datetime.datetime.strptime(c, "%Y%m%d" if (len(c) == 8 and "-" not in c) else "%Y-%m-%d").date()
    except Exception:
        return datetime.date.today()


def parse_date_for_sort(date_str):
    s = safe_str(date_str)
    if not s:
        return datetime.date(9999, 12, 31)
    try:
        c = s.replace(" ", "").rstrip(".").replace(".", "-").replace("/", "-")[:10]
        if len(c) == 8 and c.count("-") == 2 and len(c.split("-")[0]) == 2:
            c = "20" + c
        return datetime.datetime.strptime(c, "%Y%m%d" if (len(c) == 8 and "-" not in c) else "%Y-%m-%d").date()
    except Exception:
        return datetime.date(9999, 12, 31)


def is_inactive_row(row) -> bool:
    g = get_gubun_value(row)
    return (g in INACTIVE_STATUS_ALL) or g.startswith("비활성")


def normalize_role_label(row) -> str:
    g, c = get_gubun_value(row), safe_str(row.get("학년(담임)", row.get("반", "")))
    if "목사" in g:
        return "목사님"
    if "전도사" in g:
        return "전도사님"
    if "교역자" in g:
        return "교역자"
    if g in ["선생님", "교사"]:
        return "선생님"
    if g in ["학생", "새친구", "일반"] or is_inactive_row(row):
        for kws, lbl in [(["목사님", "목사"], "목사님"), (["전도사님", "전도사"], "전도사님"), (["교역자"], "교역자"), (["선생님", "교사"], "선생님")]:
            if any(k in c for k in kws):
                return lbl
        return "학생"
    return g


def get_inactive_display_text(row) -> str:
    g = get_gubun_value(row)
    if not is_inactive_row(row):
        return ""
    if g.startswith("비활성"):
        extra = re.sub(r"^비활성\s*[:\-]?\s*", "", g).strip()
        if extra:
            return extra
    return (get_memo2(row) or get_memo1(row) or g) if g in ("비활성", "타교회") else g


def is_new_friend_row(row) -> bool:
    return (get_gubun_value(row) == "새친구") or ("새친구" in get_combined_memo(row))


def get_role(row) -> str:
    lbl = normalize_role_label(row)
    return "pastor" if lbl in ("목사님", "교역자") else ("teacher" if lbl in ("전도사님", "선생님", "교사") else "student")


def base_class_code(raw_cls: str) -> str:
    s = safe_str(raw_cls)
    return s.split("(")[0].strip() if "(" in s else s


def is_staff_group_name(cls_name: str) -> bool:
    c = safe_str(cls_name).replace(" ", "")
    return any(k in c for k in ["선생님", "교사", "교역자", "목사", "전도사", "임원"])


def natural_sort_key(s):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"([0-9]+)", str(s).replace(" ", ""))]


def class_sort_key(c):
    c_str = str(c).replace(" ", "")
    pri = 3 if any(k in c_str for k in ["교역자", "전도사", "목사"]) else (2 if any(k in c_str for k in ["선생님", "교사", "임원"]) else 1)
    return (pri, natural_sort_key(c_str))


def extract_staff_position(row) -> str:
    """직책 추출: 1순위 '직책' 컬럼, 2순위 이름/비고의 부장·부감·총무·회계·서기"""
    explicit = safe_str(row.get("직책", ""))
    if explicit and explicit != "없음":
        return explicit
    if row.get("role") not in ("teacher", "pastor"):
        return ""
    txt = f"{safe_str(row.get('이름', ''))} {safe_str(row.get('combined_memo', ''))}"
    for pos in ["부장", "부감", "총무", "회계", "서기", "찬양", "미디어"]:
        if pos in txt:
            return pos
    return ""


def parse_assigned_info(row, cls_col: str) -> tuple:
    """(담당반 코드, 역할 '담임'|'보조'|'') 반환"""
    explicit = safe_str(row.get("담당반", ""))
    if explicit and explicit != "없음":
        is_sub = "보조" in explicit
        code = re.sub(r"\s*(담임|보조|교사|선생님)\s*", "", base_class_code(explicit)).strip()
        return (code, "보조" if is_sub else "담임") if code else ("", "")

    if row.get("role") not in ("teacher", "pastor"):
        return ("", "")

    cur_c = safe_str(row.get(cls_col, ""))
    memo = safe_str(row.get("combined_memo", "")).replace(" ", "")
    is_sub_memo = "보조" in memo
    if cur_c and not is_staff_group_name(cur_c):
        return (base_class_code(cur_c), "보조" if is_sub_memo else "담임")

    m1 = re.search(r"([1-6]-[1-9])\s*(담임|보조|반)?", memo)
    if m1:
        return (m1.group(1), "보조" if (m1.group(2) == "보조" or is_sub_memo) else "담임")
    m2 = re.search(r"([1-6]학년)\s*(담임|보조)", memo)
    if m2:
        return (m2.group(1), m2.group(2))
    return ("", "")


def format_assigned_storage(cls_code: str, role_type: str) -> str:
    c = base_class_code(cls_code)
    if not c or c == "없음":
        return ""
    return f"{c} 보조" if role_type == "보조" else c


def parse_class_order_nums(cls_code: str) -> tuple:
    s = safe_str(cls_code).replace(" ", "")
    m = re.match(r"^(\d+)-(\d+)$", s)
    if m:
        return (int(m.group(1)), int(m.group(2)))
    m2 = re.match(r"^(\d+)학년$", s)
    return (int(m2.group(1)), 0) if m2 else (90, 90)


def get_teacher_sort_tuple(row) -> tuple:
    """목사 → 전도사 → 부장 → 부감 → 총무 → 회계 → 서기 → 1-1 담임 → 1-1 보조 ... → 기타"""
    nm = safe_str(row.get("이름", ""))
    if row.get("is_inactive"):
        return (9, 99, 99, 99, 9, nm)
    pos = safe_str(row.get("staff_pos", ""))
    asgn = safe_str(row.get("assigned_class", ""))
    asgn_role = safe_str(row.get("assigned_role", ""))
    text = f"{nm} {safe_str(row.get('combined_memo', ''))} {safe_str(row.get('role_label', ''))} {pos}"

    m_num = re.search(r"\[(\d+)\]", text)
    if m_num:
        return (0, int(m_num.group(1)), 0, 0, 0, nm)
    for kw, rk in [("목사", 5), ("전도사", 10), ("부장", 20), ("부감", 30), ("총무", 40), ("회계", 50), ("서기", 55)]:
        if kw in text:
            return (0 if rk <= 10 else 1, rk, 0, 0, 0, nm)
    if asgn:
        g_n, c_n = parse_class_order_nums(asgn)
        return (2, 60, g_n, c_n, 0 if asgn_role != "보조" else 1, nm)
    return (3, 70, 99, 99, 0, nm)


def get_teachers_for_class(raw_class: str, df_all: pd.DataFrame, cls_col: str) -> list:
    if df_all is None or df_all.empty or is_staff_group_name(raw_class):
        return []
    code = base_class_code(raw_class)
    if not code:
        return []
    staff_df = df_all[(df_all["role"].isin(["teacher", "pastor"])) & (~df_all["is_inactive"])].copy()
    if staff_df.empty:
        return []
    matched = staff_df[
        (staff_df["assigned_class"].astype(str).str.strip() == code)
        | (staff_df[cls_col].apply(base_class_code) == code)
    ].copy()
    if matched.empty:
        return []
    matched["_s"] = matched.apply(lambda r: (0 if r["assigned_role"] != "보조" else 1, get_teacher_sort_tuple(r)), axis=1)
    return [r.to_dict() for _, r in matched.sort_values(by="_s").iterrows()]


def get_class_display_title(raw_class: str, df_all: pd.DataFrame, cls_col: str) -> str:
    c_str = safe_str(raw_class)
    if not c_str or is_staff_group_name(c_str):
        return c_str
    code = base_class_code(c_str)
    teachers = get_teachers_for_class(c_str, df_all, cls_col)
    if teachers:
        has_sub = any(t.get("assigned_role") == "보조" for t in teachers)
        parts = []
        for t in teachers:
            nm = safe_str(t.get("이름", ""))
            if not nm:
                continue
            r_type = t.get("assigned_role", "담임")
            if r_type == "보조":
                parts.append(f"{nm} 보조")
            elif has_sub:
                parts.append(f"{nm} 담임")
            else:
                parts.append(nm if any(k in nm for k in ["선생님", "교사", "목사", "전도사"]) else f"{nm} 선생님")
        if parts:
            return f"{code} ({' · '.join(parts)})"
    return c_str


def is_enrolled_at_date(row, target_date):
    reg_str = safe_str(row.get("등록일", ""))
    if reg_str and parse_date_safe(reg_str) > target_date:
        return False
    if is_inactive_row(row):
        ch = safe_str(row.get("변동일", ""))
        return parse_date_safe(ch) > target_date if ch else False
    return True


def get_date_from_week_str(w_str):
    w_str = str(w_str).strip()
    if w_str.endswith("주"):
        try:
            return start_date + datetime.timedelta(days=(int(w_str.replace("주", "")) - 1) * 7)
        except Exception:
            pass
    return parse_date_safe(w_str)


def format_week_display(w_str):
    w_str = str(w_str).strip()
    return f"{w_str} ({get_date_from_week_str(w_str).strftime('%m/%d')})" if w_str.endswith("주") else w_str


def is_video_url(url: str) -> bool:
    u = safe_str(url).lower()
    return bool(u) and (("vid=1" in u) or any(ext in u for ext in [".mp4", ".mov", ".m4v", ".webm"]))


def normalize_media_url(url: str) -> str:
    return safe_str(url).replace("&vid=1", "").replace("?vid=1", "")


def clean_person_name_for_match(name: str) -> str:
    return re.sub(r"\s+", "", re.sub(r"\([^)]*\)", "", safe_str(name)))


def photo_picker_stable(upload_label: str, camera_label: str, key_prefix: str, multiple: bool = False):
    ver = st.session_state.get(f"_upver_{key_prefix}", 0)
    stage_key, cam_key = f"_staged_{key_prefix}", f"_camtog_{key_prefix}"
    uploaded = st.file_uploader(upload_label, type=None, accept_multiple_files=multiple, key=f"up_{key_prefix}_v{ver}")
    use_cam = st.toggle(f"📷 {camera_label}", value=False, key=cam_key)
    cam_file = st.camera_input(camera_label, key=f"cam_{key_prefix}_v{ver}") if use_cam else None

    if multiple:
        staged = list(st.session_state.get(stage_key, []))
        sigs = {(x["name"], len(x["data"])) for x in staged}
        incoming = (list(uploaded) if uploaded else []) + ([cam_file] if cam_file is not None else [])
        for f_obj in incoming:
            try:
                raw_b = f_obj.getvalue()
                if raw_b and len(raw_b) >= 16:
                    fn = safe_str(getattr(f_obj, "name", "")) or f"photo_{len(staged) + 1}.jpg"
                    ft = safe_str(getattr(f_obj, "type", "")) or "image/jpeg"
                    if (fn, len(raw_b)) not in sigs and len(staged) < 15:
                        staged.append({"name": fn, "type": ft, "data": raw_b})
                        sigs.add((fn, len(raw_b)))
            except Exception:
                pass
        st.session_state[stage_key] = staged
        if staged:
            c1, c2 = st.columns([3.2, 1.0], gap="small")
            pv = ", ".join([x["name"] for x in staged[:3]]) + (f" 외 {len(staged) - 3}건" if len(staged) > 3 else "")
            c1.markdown(f"<div class='staged-box'>✅ 첨부 완료 ({len(staged)}개): {esc(pv)}</div>", unsafe_allow_html=True)
            if c2.button("🗑️ 비우기", key=f"clr_{key_prefix}_v{ver}", use_container_width=True):
                st.session_state["_pending_media_reset"] = [key_prefix]
                st.rerun()
        return staged

    inc = cam_file if cam_file is not None else uploaded
    if inc is not None:
        try:
            raw_b = inc.getvalue()
            if raw_b and len(raw_b) >= 16:
                st.session_state[stage_key] = {
                    "name": safe_str(getattr(inc, "name", "")) or "photo.jpg",
                    "type": safe_str(getattr(inc, "type", "")) or "image/jpeg",
                    "data": raw_b,
                }
        except Exception:
            pass
    item = st.session_state.get(stage_key)
    if item:
        c1, c2 = st.columns([3.2, 1.0], gap="small")
        c1.markdown(f"<div class='staged-box'>✅ 첨부 완료: {esc(item['name'])} ({max(1, len(item['data']) // 1024):,}KB)</div>", unsafe_allow_html=True)
        if c2.button("🗑️ 취소", key=f"clr_{key_prefix}_v{ver}", use_container_width=True):
            st.session_state["_pending_media_reset"] = [key_prefix]
            st.rerun()
    return item


def upload_staged_media(media_item, label_name: str) -> str:
    if not media_item or not isinstance(media_item, dict) or not media_item.get("data") or len(media_item["data"]) < 16:
        return ""
    img, buf, file_data = None, None, media_item["data"]
    try:
        orig_name = safe_str(media_item.get("name", "")) or "photo.jpg"
        orig_ext = "." + orig_name.split(".")[-1].strip().lower() if "." in orig_name else ".jpg"
        clean_name = re.sub(r"[^a-zA-Z0-9ㄱ-ㅣ가-힣_-]", "", str(label_name).strip()) or "첨부파일"
        final_fn = f"{clean_name}_{int(time.time())}_{str(uuid.uuid4())[:5]}{orig_ext}"
        mime = safe_str(media_item.get("type", "")) or "image/jpeg"
        is_vid = mime.startswith("video") or any(ext in orig_ext for ext in [".mp4", ".mov", ".m4v", ".webm"])

        if not is_vid:
            try:
                try:
                    import pillow_heif
                    pillow_heif.register_heif_opener()
                except Exception:
                    pass
                from PIL import Image, ImageOps
                img = Image.open(io.BytesIO(file_data))
                try:
                    img = ImageOps.exif_transpose(img)
                except Exception:
                    pass
                if img.mode != "RGB":
                    img = img.convert("RGB")
                img.thumbnail((1024, 1024))
                buf = io.BytesIO()
                img.save(buf, format="JPEG", quality=80, optimize=True)
                file_data, mime, final_fn = buf.getvalue(), "image/jpeg", final_fn.rsplit(".", 1)[0] + ".jpg"
            except Exception:
                if not mime.startswith("image"):
                    mime = "image/jpeg"
            finally:
                for o in (img, buf):
                    if o is not None:
                        try:
                            o.close()
                        except Exception:
                            pass

        payload = {"fileName": final_fn, "mimeType": mime, "base64Data": base64.b64encode(file_data).decode("utf-8")}
        proxy_key = get_secret_safe("PROXY_AUTH_KEY", "")
        auth_h = {"Authorization": f"Bearer {proxy_key}"} if proxy_key else {}
        res_url, last_err = "", ""
        for attempt in range(3):
            try:
                res = requests.post(GOOGLE_PROXY_URL, json=payload, headers=auth_h if (attempt == 0 and auth_h) else {}, timeout=120)
                if res.status_code == 200:
                    url = safe_str(res.json().get("fileUrl", ""))
                    if url:
                        if is_vid and "vid=1" not in url:
                            url += "&vid=1" if "?" in url else "?vid=1"
                        st.toast(f"✅ '{orig_name}' 업로드 완료!", icon="🎉")
                        res_url = url
                        break
                    last_err = f"fileUrl 없음 ({res.text[:60]})"
                else:
                    last_err = f"HTTP {res.status_code}"
            except Exception as ex:
                last_err = str(ex)
            time.sleep(1.0)
        if not res_url:
            st.error(f"❌ '{orig_name}' 업로드 실패: {last_err}")
        return res_url
    except Exception as e:
        st.error(f"❌ 업로드 오류: {e}")
        return ""
    finally:
        gc.collect()


def sync_sheet_sorted_by_date(ws_target, min_cols: int = 5, date_col_name: str = "날짜", num_col_name: str = "번호"):
    if ws_target is None:
        return
    all_vals = gs_retry(ws_target.get_all_values)
    if len(all_vals) <= 1:
        return
    header = [str(h).strip() for h in all_vals[0]]
    col_cnt = max(len(header), min_cols)
    d_idx = header.index(date_col_name) if date_col_name in header else 1
    n_idx = header.index(num_col_name) if num_col_name in header else -1

    rows = []
    for i, r in enumerate(all_vals[1:]):
        pad = list(r) + [""] * max(0, col_cnt - len(r))
        if any(safe_str(c) for c in pad):
            rows.append((parse_date_for_sort(pad[d_idx]), i, pad[:col_cnt]))
    rows.sort(key=lambda x: (x[0], x[1]))

    cells = []
    for ni, (_, _, rv) in enumerate(rows, start=1):
        if n_idx >= 0:
            rv[n_idx] = str(ni)
        for ci, v in enumerate(rv, start=1):
            cells.append(gspread.Cell(ni + 1, ci, str(v)))
    for cr in range(len(rows) + 2, len(all_vals) + 1):
        for ci in range(1, col_cnt + 1):
            cells.append(gspread.Cell(cr, ci, ""))
    if cells:
        chunked_update(ws_target, cells)


def finish_and_return(msg: str, next_sub_key: str = None, next_sub_val: str = None, reset_media_keys=None):
    if next_sub_key and next_sub_val is not None:
        st.session_state["_pending_sub"] = (next_sub_key, next_sub_val)
    if reset_media_keys:
        st.session_state["_pending_media_reset"] = [reset_media_keys] if isinstance(reset_media_keys, str) else list(reset_media_keys)
    st.session_state["last_sync_time"] = datetime.datetime.now().strftime("%H:%M:%S")
    st.toast(msg, icon="✅")
    st.success(msg)
    fetch_sheet_values_by_id.clear()
    time.sleep(0.45)
    st.rerun()


def build_event_a4_html(rows_df: pd.DataFrame, doc_title: str, get_photo_fn, include_summary: bool = True) -> str:
    parts = [
        f"<!DOCTYPE html><html lang='ko'><head><meta charset='utf-8'><title>{esc(doc_title)}</title><style>",
        "@page { size: A4 portrait; margin: 12mm; } * { box-sizing: border-box; }",
        "body { font-family: 'Malgun Gothic','Apple SD Gothic Neo',sans-serif; color: #1e293b; margin: 0; padding: 16px 10px 40px; background: #e2e8f0; }",
        ".toolbar { max-width: 210mm; margin: 0 auto 12px; display: flex; justify-content: space-between; align-items: center; }",
        ".print-btn { background: #0366d6; color: #fff; border: none; padding: 9px 18px; border-radius: 7px; font-weight: 700; cursor: pointer; }",
        ".a4-page { width: 210mm; max-width: 100%; min-height: 280mm; margin: 0 auto 18px; padding: 14mm 13mm; background: #fff; border-radius: 6px; box-shadow: 0 4px 14px rgba(15,23,42,0.12); page-break-after: always; break-after: page; }",
        ".a4-page:last-child { page-break-after: auto; break-after: auto; }",
        "h1 { text-align: center; color: #0366d6; font-size: 19px; margin: 0 0 14px; padding-bottom: 8px; border-bottom: 2px solid #0366d6; }",
        "table { width: 100%; border-collapse: collapse; table-layout: fixed; } th, td { border: 1px solid #cbd5e1; padding: 6px 7px; vertical-align: middle; line-height: 1.35; }",
        "th { background: #eff6ff; color: #1e3a8a; font-size: 12px; text-align: center; }",
        ".c-no { width: 7%; text-align: center; font-size: 11px; } .c-date { width: 17%; text-align: center; white-space: nowrap; font-size: 11px; }",
        ".c-title { width: 28%; font-size: 11.5px; font-weight: 700; word-break: keep-all; } .c-desc { width: 48%; font-size: 11px; word-break: break-word; }",
        ".ev-header { display: flex; justify-content: space-between; align-items: baseline; background: #f1f8ff; border-left: 5px solid #0366d6; padding: 9px 12px; border-radius: 6px; margin-bottom: 10px; }",
        ".ev-title { font-size: 16px; font-weight: 800; color: #0b4ea2; } .ev-date { font-size: 12px; font-weight: 700; color: #475569; white-space: nowrap; }",
        ".ev-body { font-size: 12.5px; line-height: 1.55; margin: 0 2px 8px; white-space: pre-wrap; word-break: break-word; }",
        ".ev-notice { font-size: 11.5px; color: #b91c1c; background: #fef2f2; border: 1px solid #fecaca; padding: 6px 9px; border-radius: 5px; margin-bottom: 10px; }",
        ".photo-grid { display: grid; gap: 8px; margin-top: 10px; } .cnt-1 { grid-template-columns: 1fr; max-width: 420px; margin: 10px auto 0; }",
        ".cnt-2 { grid-template-columns: repeat(2, 1fr); } .cnt-3 { grid-template-columns: repeat(3, 1fr); }",
        ".photo-card { break-inside: avoid; border: 1px solid #e2e8f0; border-radius: 6px; overflow: hidden; background: #f8fafc; display: flex; align-items: center; justify-content: center; padding: 2px; }",
        ".cnt-1 .photo-card { height: 270px; } .cnt-2 .photo-card { height: 185px; } .cnt-3 .photo-card { height: 145px; } .compact .photo-card { height: 115px; }",
        ".photo-card img { max-width: 100%; max-height: 100%; object-fit: contain; display: block; }",
        ".vid-note { font-size: 11px; color: #475569; margin-top: 10px; padding-top: 6px; border-top: 1px dashed #cbd5e1; }",
        "@media print { body { background: #fff; padding: 0; } .no-print { display: none !important; } .a4-page { width: auto; min-height: auto; margin: 0; padding: 0; box-shadow: none; } }",
        "</style></head><body><div class='toolbar no-print'><span style='font-size:12px;'>💡 행사 1건당 A4 1페이지씩 구성되었습니다.</span><button class='print-btn' onclick='window.print()'>🖨️ A4 인쇄 / PDF 저장</button></div>",
    ]
    if include_summary:
        parts.append(f"<div class='a4-page'><h1>{esc(doc_title)}</h1><table><thead><tr><th style='width:7%;'>번호</th><th style='width:17%;'>날짜</th><th style='width:28%;'>행사명</th><th style='width:48%;'>세부내용</th></tr></thead><tbody>")
        for idx_s, (_, r_e) in enumerate(rows_df.iterrows(), 1):
            d_txt = safe_str(r_e.get("세부내용", ""))
            parts.append(f"<tr><td class='c-no'>{idx_s}</td><td class='c-date'>{esc(r_e.get('날짜', ''))}</td><td class='c-title'>{esc(r_e.get('활동명', ''))}</td><td class='c-desc'>{esc(d_txt[:95] + ('...' if len(d_txt) > 95 else ''))}</td></tr>")
        parts.append("</tbody></table></div>")

    total_ev = len(rows_df)
    for idx_ev, (_, r_e) in enumerate(rows_df.iterrows(), 1):
        urls = [get_photo_fn(r_e, i) for i in range(1, 16) if get_photo_fn(r_e, i).startswith("http")]
        imgs = [normalize_media_url(u) for u in urls if not is_video_url(u)]
        vids = [normalize_media_url(u) for u in urls if is_video_url(u)]
        parts.append(f"<div class='a4-page'><div class='ev-header'><span class='ev-title'>{f'{idx_ev}. ' if total_ev > 1 else ''}{esc(r_e.get('활동명', ''))}</span><span class='ev-date'>📅 {esc(r_e.get('날짜', ''))}</span></div>")
        if safe_str(r_e.get("세부내용", "")):
            parts.append(f"<div class='ev-body'>{esc(r_e.get('세부내용', ''))}</div>")
        if safe_str(r_e.get("공지사항", "")):
            parts.append(f"<div class='ev-notice'><strong>📢 공지:</strong> {esc(r_e.get('공지사항', ''))}</div>")
        if imgs:
            g_cls = "photo-grid cnt-1" if len(imgs) == 1 else ("photo-grid cnt-2" if len(imgs) <= 4 else ("photo-grid cnt-3" if len(imgs) <= 9 else "photo-grid cnt-3 compact"))
            parts.append(f"<div class='{g_cls}'>" + "".join([f"<div class='photo-card'><img src='{u}'></div>" for u in imgs]) + "</div>")
        if vids:
            parts.append("<div class='vid-note'>🎬 첨부 동영상: " + " | ".join([f"<a href='{u}' target='_blank'>동영상 {i}</a>" for i, u in enumerate(vids, 1)]) + "</div>")
        parts.append("</div>")
    parts.append("</body></html>")
    return "".join(parts)


# ==========================================
# 4. 구글 시트 연동 (batchGet 1회 조회)
# ==========================================
@st.cache_resource
def init_connection():
    scopes = ["https://www.googleapis.com/auth/spreadsheets", "https://www.googleapis.com/auth/drive"]
    return gspread.authorize(Credentials.from_service_account_info(st.secrets["gcp_service_account"], scopes=scopes))


@st.cache_resource
def get_worksheets_for_sheet(sheet_id: str):
    sh = gs_retry(init_connection().open_by_key, sheet_id)
    ex = {w.title: w for w in gs_retry(sh.worksheets)}

    def get_or_mk(title, rows, cols, hdrs):
        if title in ex:
            return ex[title]
        w = gs_retry(sh.add_worksheet, title, rows, cols)
        gs_retry(w.append_row, hdrs)
        return w

    return (
        sh,
        get_or_mk("교적부", 300, 70, ROSTER_2027_HEADERS),
        get_or_mk("활동간식", 500, 20, ["날짜", "활동명", "세부내용", "공지사항"] + [f"사진{i}" for i in range(1, 16)] + ["등록일"]),
        get_or_mk("주차별통계", 200, 15, ["주차", "행사명", "유년부 재적", "유년부 출석", "추가", "유년부 합계", "교사재적", "교사출석", "총합", "비고", "업데이트일시"]),
        get_or_mk("영수증", 500, 10, ["번호", "날짜", "구매처", "내용", "비용", "비고", "영수증사진"]),
        get_or_mk("회비입금", 500, 10, ["번호", "날짜", "입금자명", "입금액", "비고"]),
        get_or_mk("회비지출", 500, 10, ["번호", "날짜", "내용", "지출액", "비고", "영수증사진"]),
        get_or_mk("기도순서", 500, 5, ["번호", "날짜", "이름", "비고"]),
        get_or_mk("주보관리", 60, 10, ["주차", "날짜", "주보이미지1", "주보이미지2", "비고", "업데이트일시"]),
    )


@st.cache_data(ttl=180, max_entries=4)
def fetch_sheet_values_by_id(sheet_id: str):
    sh, *ws_list = get_worksheets_for_sheet(sheet_id)
    try:
        v_ranges = gs_retry(sh.values_batch_get, [f"'{w.title}'" for w in ws_list]).get("valueRanges", [])
        if len(v_ranges) == len(ws_list):
            return [vr.get("values", []) for vr in v_ranges]
    except Exception:
        pass
    return [gs_retry(w.get_all_values) for w in ws_list]


@st.cache_data(ttl=600, max_entries=2)
def build_legacy_photo_lookup(current_sheet_id: str) -> dict:
    pmap, seen = {}, set()
    for sid in [YEAR_CONFIG["2026"]["sheet_id"], current_sheet_id]:
        if not sid or sid in seen:
            continue
        seen.add(sid)
        try:
            if sid == current_sheet_id:
                vals = fetch_sheet_values_by_id(sid)
                m_vals = vals[0] if vals else []
            else:
                sh_old = gs_retry(init_connection().open_by_key, sid)
                vr = gs_retry(sh_old.values_batch_get, ["'교적부'"]).get("valueRanges", [])
                m_vals = vr[0].get("values", []) if vr else []
            if len(m_vals) < 2:
                continue
            hr = [str(c).strip() for c in m_vals[0]]
            if "사진" not in hr or "이름" not in hr:
                continue
            pi, ni, ii = hr.index("사진"), hr.index("이름"), (hr.index("학생ID") if "학생ID" in hr else -1)
            for rv in m_vals[1:]:
                if len(rv) <= max(pi, ni):
                    continue
                pu, nm = safe_str(rv[pi]), safe_str(rv[ni])
                if not pu.startswith("http") or not nm:
                    continue
                pmap.setdefault(f"name:{clean_person_name_for_match(nm)}", pu)
                pmap.setdefault(f"raw:{nm}", pu)
                if ii >= 0 and len(rv) > ii and safe_str(rv[ii]):
                    pmap.setdefault(f"id:{safe_str(rv[ii])}", pu)
        except Exception:
            continue
    return pmap


def match_existing_photo(row, plookup: dict) -> str:
    cur = safe_str(row.get("사진", ""))
    if cur.startswith("http"):
        return cur
    sid, nm = safe_str(row.get("학생ID", "")), safe_str(row.get("이름", ""))
    for k in [f"id:{sid}", f"name:{clean_person_name_for_match(nm)}", f"raw:{nm}"]:
        if plookup.get(k, "").startswith("http"):
            return plookup[k]
    return ""


def force_refresh_data():
    st.cache_data.clear()
    st.session_state["last_sync_time"] = datetime.datetime.now().strftime("%H:%M:%S")
    st.rerun()


def append_member_record(ws_target, sheet_headers, fields: dict, staged_photo=None):
    nm = safe_str(fields.get("이름", ""))
    p_url = upload_staged_media(staged_photo, nm) if staged_photo else ""
    if not p_url:
        p_url = match_existing_photo({"이름": nm}, build_legacy_photo_lookup(ACTIVE_SHEET_ID))
    actual_h = ensure_roster_columns(
        ws_target,
        safe_get_headers(ws_target, sheet_headers) or list(ROSTER_2027_HEADERS),
        ["구분", "직책", "담당반", "비고1", "비고2", "사진", "생년월일", "등록일", "변동일"],
    )
    h_map = {str(h).strip(): idx for idx, h in enumerate(actual_h)}
    row = [""] * len(actual_h)
    today_s = datetime.date.today().strftime("%Y-%m-%d")
    vals = {
        "학생ID": f"S{current_year[2:]}-{str(uuid.uuid4())[:4].upper()}",
        "이름": nm,
        "학년(담임)": safe_str(fields.get("소속", "")),
        "반": safe_str(fields.get("소속", "")),
        "생년월일": safe_str(fields.get("생년월일", "")),
        "구분": safe_str(fields.get("구분", "학생")),
        "학교상태": safe_str(fields.get("구분", "학생")),
        "직책": safe_str(fields.get("직책", "")),
        "담당반": safe_str(fields.get("담당반", "")),
        "등록일": safe_str(fields.get("등록일", "")) or today_s,
        "변동일": safe_str(fields.get("변동일", "")),
        "학교": safe_str(fields.get("학교", "")),
        "부모(아빠/엄마)": safe_str(fields.get("부모", "")),
        "연락처": safe_str(fields.get("연락처", "")),
        "주소": safe_str(fields.get("주소", "")),
        "비고1": safe_str(fields.get("비고", "")),
        "비고": safe_str(fields.get("비고", "")),
        "비고2": safe_str(fields.get("비고2", "")),
        "사진": p_url,
    }
    for k, v in vals.items():
        if k in h_map:
            row[h_map[k]] = v
    gs_retry(ws_target.append_row, row)


def get_all_data(year_str: str):
    sheet_id = YEAR_CONFIG[year_str]["sheet_id"]
    try:
        _, *worksheets = get_worksheets_for_sheet(sheet_id)
        values_list = fetch_sheet_values_by_id(sheet_id)
        dfs = []
        for vals in values_list:
            cols = [str(c).strip() for c in vals[0]] if len(vals) > 0 else []
            if len(vals) > 1 and cols:
                df_t = pd.DataFrame([list(r)[:len(cols)] + [""] * max(0, len(cols) - len(r)) for r in vals[1:]], columns=cols)
                df_t["sheet_row"] = range(2, len(df_t) + 2)
            else:
                df_t = pd.DataFrame(columns=cols)
            dfs.append(df_t)
        df_m, df_a, df_s, df_r, df_in, df_out, df_p, df_b = dfs

        if not df_m.empty and "이름" in df_m.columns:
            df_m = df_m[df_m["이름"].astype(str).str.strip().ne("") & ~df_m["이름"].isin(["None", "nan", ""])]
        if not df_m.empty:
            df_m["구분"] = df_m.apply(get_gubun_value, axis=1)
            for col_d in ["직책", "담당반", "비고2", "사진"]:
                if col_d not in df_m.columns:
                    df_m[col_d] = ""
            df_m["비고1"] = df_m.apply(get_memo1, axis=1)
            df_m["비고2"] = df_m.apply(get_memo2, axis=1)
            plookup = build_legacy_photo_lookup(sheet_id)
            df_m["사진"] = df_m.apply(lambda r: match_existing_photo(r, plookup), axis=1)

        first_h = [str(c).strip() for c in values_list[0][0]] if len(values_list[0]) > 0 else []
        return (
            worksheets[0], df_m, first_h,
            worksheets[1], df_a, worksheets[2], df_s,
            worksheets[3], df_r, worksheets[4], df_in,
            worksheets[5], df_out, worksheets[6], df_p,
            worksheets[7], df_b,
        )
    except Exception as e:
        st.error(f"❌ {year_str}년 시트 로딩 오류: {format_api_error(e)}")
        return (None, pd.DataFrame(), []) + (None, pd.DataFrame()) * 7


ws, df, headers, ws_act, df_act, ws_stat, df_stat, ws_r, df_r, ws_in, df_in, ws_out, df_out, ws_p, df_p, ws_b, df_b = get_all_data(current_year)

# ==========================================
# 5. 구분된 상단 메뉴바
# ==========================================
allowed_menus = COMMON_MENUS + (FINANCE_MENU_LIST if is_admin_user else [])
if st.session_state["current_menu"] not in allowed_menus:
    st.session_state["current_menu"] = "🏫 반"

with st.container(border=True):
    st.markdown('<div class="top-nav-marker"></div>', unsafe_allow_html=True)
    st.markdown(
        f"<div class='top-brand-bar'><div class='top-brand-title'>🌱 {current_year} 슈팅스타 유년부</div>"
        f"<span class='role-pill {'role-admin' if is_admin_user else 'role-user'}'>{'관리자 모드' if is_admin_user else '일반 사용자'}</span></div>",
        unsafe_allow_html=True,
    )
    cur_y = st.session_state["selected_year"]
    ctrl = st.columns([1.0, 1.0, 1.25, 0.85, 0.85], gap="small")
    ctrl[0].button("26년", key="top_y26", use_container_width=True, type="primary" if cur_y == "2026" else "secondary", on_click=select_year_callback, args=("2026",))
    ctrl[1].button("27년", key="top_y27", use_container_width=True, type="primary" if cur_y == "2027" else "secondary", on_click=select_year_callback, args=("2027",))
    if ctrl[2].button("🔄 동기화", use_container_width=True, key="top_sync"):
        force_refresh_data()
    if ctrl[3].button("A-", use_container_width=True, key="top_fm"):
        st.session_state["base_font_size"] = max(13.0, round(font_px - 1.0, 1))
        st.rerun()
    if ctrl[4].button("A+", use_container_width=True, key="top_fp"):
        st.session_state["base_font_size"] = min(23.0, round(font_px + 1.0, 1))
        st.rerun()

    st.markdown('<div class="nav-section-divider">📌 주요 메뉴</div>', unsafe_allow_html=True)
    for rs in range(0, len(COMMON_MENUS), 3):
        m_cols = st.columns(3, gap="small")
        for ic, mn in enumerate(COMMON_MENUS[rs : rs + 3]):
            m_cols[ic].button(MENU_SHORT_LABELS[mn], key=f"tm_{rs + ic}", type="primary" if st.session_state["current_menu"] == mn else "secondary", use_container_width=True, on_click=switch_menu_callback, args=(mn,))

    if is_admin_user:
        st.markdown('<div class="nav-section-divider admin-div">🔐 관리자 재정 관리</div>', unsafe_allow_html=True)
        fc = st.columns(2, gap="small")
        for i_f, fn in enumerate(FINANCE_MENU_LIST):
            fc[i_f].button(MENU_SHORT_LABELS[fn], key=f"tfm_{i_f}", type="primary" if st.session_state["current_menu"] == fn else "secondary", use_container_width=True, on_click=switch_menu_callback, args=(fn,))

if df is None or df.empty:
    st.warning(f"⚠️ {current_year}년 `교적부` 데이터가 비어 있거나 시트 공유 권한 확인이 필요합니다.")
    if st.button("🔄 지금 다시 불러오기", type="primary"):
        force_refresh_data()
    st.stop()

class_col = "학년(담임)" if "학년(담임)" in df.columns else ("반" if "반" in df.columns else "")
if not class_col:
    df["학년(담임)"] = "미배정"
    class_col = "학년(담임)"

req_cols = ["학생ID", "학년(담임)", "이름", "생년월일", "구분", "직책", "담당반", "등록일", "변동일", "학교", "부모(아빠/엄마)", "연락처", "주소", "비고1", "비고2"]
available_cols = [c for c in req_cols if c in df.columns]

base_class_choices = sorted(list({safe_str(c) for c in df[class_col].dropna() if safe_str(c)} | set(DEFAULT_CLASS_TEMPLATES)), key=class_sort_key)
student_class_choices = sorted(
    list({base_class_code(c) for c in df[class_col].dropna() if safe_str(c) and not is_staff_group_name(c) and base_class_code(c)} | set(STUDENT_CLASS_TEMPLATES)),
    key=class_sort_key,
)

df["role"] = df.apply(get_role, axis=1)
df["role_label"] = df.apply(normalize_role_label, axis=1)
df["is_inactive"] = df.apply(is_inactive_row, axis=1)
df["inactive_text"] = df.apply(get_inactive_display_text, axis=1)
df["is_new_friend"] = df.apply(is_new_friend_row, axis=1)
df["combined_memo"] = df.apply(get_combined_memo, axis=1)
df["staff_pos"] = df.apply(extract_staff_position, axis=1)
_asgn_parsed = df.apply(lambda r: parse_assigned_info(r, class_col), axis=1)
df["assigned_class"] = _asgn_parsed.apply(lambda t: t[0])
df["assigned_role"] = _asgn_parsed.apply(lambda t: t[1])

active_students = df[(df["role"] == "student") & (~df["is_inactive"])]
st_count, new_count = len(active_students[~active_students["is_new_friend"]]), len(active_students[active_students["is_new_friend"]])
active_staff = df[(df["role"].isin(["teacher", "pastor"])) & (~df["is_inactive"])]
tc_count, ps_count = len(active_staff[active_staff["role"] == "teacher"]), len(active_staff[active_staff["role"] == "pastor"])
total_inact, active_sum_calc = int(df["is_inactive"].sum()), len(df) - int(df["is_inactive"].sum())

weeks_list = [f"{i}주" for i in range(1, 53)]
custom_dates_list = [str(h) for h in headers if re.match(r"^\d{4}-\d{2}-\d{2}$", str(h))]
week_display_map = {f"{i}주": format_week_display(f"{i}주") for i in range(1, 53)}
for cd in custom_dates_list:
    week_display_map[cd] = f"📅 {cd} (수기입력)"
extended_weeks_list = weeks_list + sorted(custom_dates_list, reverse=True) + ["✏️ 직접 입력 (새 날짜)"]


# ==========================================
# 6. 중복 없는 통합 프로필 입력 폼 (수정 팝업 & 인원추가 공용)
# ==========================================
def render_streamlined_member_form(mode: str, key_prefix: str, target_dict: dict = None):
    """역할별(학생/선생님·교역자/비활성)로 꼭 필요한 칸만 깔끔하게 표시"""
    is_edit = mode == "edit"
    t = target_dict or {}

    if is_edit:
        cur_inact = is_inactive_row(t)
        cur_g = get_gubun_value(t)
        init_cat = "비활성" if cur_inact else ("선생님/교역자" if t.get("role") in ("teacher", "pastor") else "학생/새친구")
    else:
        cur_inact, cur_g, init_cat = False, "학생", "학생/새친구"

    cat_opts = ["학생/새친구", "선생님/교역자", "비활성"] if is_edit else ["학생/새친구", "선생님/교역자"]
    cat = st.radio("유형", cat_opts, index=cat_opts.index(init_cat), horizontal=True, label_visibility="collapsed", key=f"cat_{key_prefix}")

    photo_key = f"photo_{key_prefix}"
    staged_photo = photo_picker_stable("📎 프로필 사진 (앨범/파일)", "프로필 사진 촬영", photo_key, multiple=False)

    with st.form(f"form_{key_prefix}"):
        c1, c2 = st.columns(2, gap="small")
        e_name = c1.text_input("이름 (필수)", value=safe_str(t.get("이름", "")), placeholder="예: 홍길동")

        cur_cls = safe_str(t.get(class_col, ""))
        e_pos, e_assigned_store, e_change, e_school, e_parents, e_addr = "", "", safe_str(t.get("변동일", "")), safe_str(t.get("학교", "")), safe_str(t.get("부모(아빠/엄마)", "")), safe_str(t.get("주소", ""))

        if cat == "학생/새친구":
            e_gubun = c2.selectbox("구분", ["학생", "새친구"], index=1 if cur_g == "새친구" else 0)
            st_opts = student_class_choices + ([cur_cls] if (cur_cls and cur_cls not in student_class_choices and not is_staff_group_name(cur_cls)) else [])
            e_class = c1.selectbox("반 선택", st_opts, index=st_opts.index(cur_cls) if cur_cls in st_opts else 0)
            bd_default = parse_date_safe(t.get("생년월일", "")) if is_edit else datetime.date(2019, 1, 1)
            e_birth = c2.date_input("생년월일", value=bd_default, min_value=datetime.date(1940, 1, 1), max_value=datetime.date.today()).strftime("%Y-%m-%d")
            e_phone = st.text_input("연락처", value=safe_str(t.get("연락처", "")), placeholder="예: 010-0000-0000")
            e_memo = st.text_input("비고 / 특이사항", value=get_combined_memo(t))
            with st.expander("📂 추가 정보 (학교 · 부모 · 주소 · 등록일)", expanded=False):
                ec1, ec2 = st.columns(2, gap="small")
                e_school = ec1.text_input("학교", value=e_school)
                e_parents = ec2.text_input("부모(아빠/엄마)", value=e_parents)
                e_addr = st.text_input("주소", value=e_addr)
                e_reg = st.text_input("등록일 (YYYY-MM-DD)", value=safe_str(t.get("등록일", "")) or datetime.date.today().strftime("%Y-%m-%d"))

        elif cat == "선생님/교역자":
            st_g_opts = ["선생님", "전도사님", "목사님"]
            e_gubun = c2.selectbox("구분", st_g_opts, index=st_g_opts.index(cur_g) if cur_g in st_g_opts else 0)
            grp_opts = ["선생님", "교역자"] + ([cur_cls] if (cur_cls and cur_cls not in ("선생님", "교역자")) else [])
            def_grp = cur_cls if cur_cls in grp_opts else ("교역자" if e_gubun in ("목사님", "전도사님") else "선생님")
            e_class = c1.selectbox("소속 그룹", grp_opts, index=grp_opts.index(def_grp))

            cur_pos = safe_str(t.get("staff_pos", t.get("직책", ""))) or "없음"
            pos_opts = STAFF_POSITIONS + ([cur_pos] if cur_pos not in STAFF_POSITIONS else [])
            sel_pos = c2.selectbox("직책 (부장·부감·총무·회계)", pos_opts, index=pos_opts.index(cur_pos))
            e_pos = "" if sel_pos == "없음" else sel_pos

            a1, a2 = st.columns([1.4, 1.0], gap="small")
            cur_ac = safe_str(t.get("assigned_class", "")) or "없음"
            ac_opts = ["없음"] + student_class_choices + ([cur_ac] if (cur_ac != "없음" and cur_ac not in student_class_choices) else [])
            sel_ac = a1.selectbox("담당반", ac_opts, index=ac_opts.index(cur_ac))
            cur_ar = safe_str(t.get("assigned_role", "담임"))
            sel_ar = a2.selectbox("반 역할", ["담임", "보조"], index=1 if cur_ar == "보조" else 0)
            e_assigned_store = format_assigned_storage(sel_ac, sel_ar)

            b1, b2 = st.columns(2, gap="small")
            bd_default = parse_date_safe(t.get("생년월일", "")) if is_edit else datetime.date(1985, 1, 1)
            e_birth = b1.date_input("생년월일", value=bd_default, min_value=datetime.date(1940, 1, 1), max_value=datetime.date.today()).strftime("%Y-%m-%d")
            e_phone = b2.text_input("연락처", value=safe_str(t.get("연락처", "")))
            e_memo = st.text_input("비고", value=get_combined_memo(t))
            with st.expander("📂 추가 정보 (주소 · 등록일)", expanded=False):
                e_addr = st.text_input("주소", value=e_addr)
                e_reg = st.text_input("등록일 (YYYY-MM-DD)", value=safe_str(t.get("등록일", "")) or datetime.date.today().strftime("%Y-%m-%d"))

        else:  # 비활성
            cur_reason = get_inactive_display_text(t)
            r_opts = INACTIVE_REASONS + ["직접입력"]
            r_idx = r_opts.index(cur_reason) if cur_reason in INACTIVE_REASONS else (len(r_opts) - 1 if cur_reason else 0)
            sel_reason = c2.selectbox("비활성 사유", r_opts, index=r_idx)
            custom_reason = st.text_input("사유 직접 입력 ('직접입력' 선택 시)", value=cur_reason if sel_reason == "직접입력" else "")
            final_reason = (custom_reason.strip() or "안나옴") if sel_reason == "직접입력" else sel_reason
            e_gubun = final_reason if final_reason in INACTIVE_REASONS else f"비활성: {final_reason}"
            e_class = c1.selectbox("기존 반/그룹", base_class_choices, index=base_class_choices.index(cur_cls) if cur_cls in base_class_choices else 0)
            e_change = c2.text_input("변동일 (YYYY-MM-DD)", value=e_change or datetime.date.today().strftime("%Y-%m-%d"))
            e_birth = safe_str(t.get("생년월일", ""))
            e_phone = safe_str(t.get("연락처", ""))
            e_reg = safe_str(t.get("등록일", ""))
            e_memo = st.text_input("비고", value=get_combined_memo(t))

        btn_txt = "💾 수정 저장" if is_edit else "✨ 등록하기"
        if st.form_submit_button(btn_txt, type="primary", use_container_width=True):
            if not e_name.strip():
                st.error("이름을 입력해주세요.")
                return None, None
            return {
                "이름": e_name.strip(), "소속": e_class, "구분": e_gubun, "직책": e_pos,
                "담당반": e_assigned_store, "생년월일": e_birth, "등록일": e_reg.strip(),
                "변동일": e_change.strip(), "학교": e_school.strip(), "부모": e_parents.strip(),
                "연락처": e_phone.strip(), "주소": e_addr.strip(), "비고": e_memo.strip(), "비고2": "",
            }, (staged_photo, photo_key)
    return None, None


@st.dialog("👤 인원 상세 / 수정 / 삭제")
def edit_student_dialog(target_dict):
    tab_info, tab_edit, tab_del = st.tabs(["📄 정보", "✏️ 수정", "🗑️ 삭제"])
    with tab_info:
        col_i, col_f = st.columns([1, 2], gap="small")
        p_u = normalize_media_url(target_dict.get("사진", ""))
        if p_u.startswith("http"):
            col_i.markdown(f'<img src="{p_u}" class="media-thumb">', unsafe_allow_html=True)
        else:
            col_i.info("사진 없음")
        if get_inactive_display_text(target_dict):
            col_i.error(f"비활성: {get_inactive_display_text(target_dict)}")

        c1, c2 = col_f.columns(2, gap="small")
        c1.markdown(f"**이름**: {safe_str(target_dict.get('이름', ''))}")
        c2.markdown(f"**소속**: {get_class_display_title(target_dict.get(class_col, ''), df, class_col)}")
        c1.markdown(f"**구분**: {get_gubun_value(target_dict)}")
        if target_dict.get("role") in ("teacher", "pastor"):
            asgn_disp = f"{target_dict.get('assigned_class', '')} {target_dict.get('assigned_role', '')}".strip() or "-"
            c2.markdown(f"**직책/담당**: {safe_str(target_dict.get('staff_pos', '')) or '-'} / {asgn_disp}")
        else:
            c2.markdown(f"**학교**: {safe_str(target_dict.get('학교', '')) or '-'}")
        c1.markdown(f"**생년월일**: {safe_str(target_dict.get('생년월일', '')) or '-'}")
        c2.markdown(f"**연락처**: {safe_str(target_dict.get('연락처', '')) or '-'}")
        if safe_str(target_dict.get("부모(아빠/엄마)", "")):
            st.markdown(f"**부모**: {safe_str(target_dict.get('부모(아빠/엄마)', ''))}")
        if safe_str(target_dict.get("주소", "")):
            st.markdown(f"**주소**: {safe_str(target_dict.get('주소', ''))}")
        if get_combined_memo(target_dict):
            st.markdown(f"**비고**: {get_combined_memo(target_dict)}")

    with tab_edit:
        fields, media_info = render_streamlined_member_form("edit", f"ed_{current_year}_{target_dict['sheet_row']}", target_dict)
        if fields:
            staged_p, p_key = media_info
            try:
                with st.spinner("저장 중..."):
                    p_url = safe_str(target_dict.get("사진", ""))
                    if staged_p:
                        up_p = upload_staged_media(staged_p, fields["이름"])
                        if up_p:
                            p_url = up_p
                    r_idx = int(target_dict["sheet_row"])
                    actual_h = ensure_roster_columns(ws, safe_get_headers(ws, headers), ["구분", "직책", "담당반", "비고1", "비고2", "사진"])
                    umap = {
                        "이름": fields["이름"], "학년(담임)": fields["소속"], "반": fields["소속"],
                        "생년월일": fields["생년월일"], "구분": fields["구분"], "학교상태": fields["구분"],
                        "직책": fields["직책"], "담당반": fields["담당반"], "등록일": fields["등록일"],
                        "변동일": fields["변동일"], "학교": fields["학교"], "부모(아빠/엄마)": fields["부모"],
                        "연락처": fields["연락처"], "주소": fields["주소"], "비고1": fields["비고"],
                        "비고": fields["비고"], "비고2": "", "사진": p_url,
                    }
                    chunked_update(ws, [gspread.Cell(r_idx, actual_h.index(k) + 1, str(v)) for k, v in umap.items() if k in actual_h])
                finish_and_return(f"✅ '{fields['이름']}' 정보가 저장되었습니다.", reset_media_keys=p_key)
            except Exception as err:
                st.error(f"❌ 저장 실패: {format_api_error(err)}")

    with tab_del:
        t_nm = safe_str(target_dict.get("이름", ""))
        st.warning(f"⚠️ '{t_nm}' 님을 교적부에서 영구 삭제합니다.")
        ok_del = st.checkbox("삭제에 동의합니다.", key=f"cdel_{target_dict['sheet_row']}")
        if st.button("🗑️ 인원 완전 삭제", type="primary", disabled=not ok_del, use_container_width=True):
            try:
                with st.spinner("삭제 중..."):
                    gs_retry(ws.delete_rows, int(target_dict["sheet_row"]))
                finish_and_return(f"🗑️ '{t_nm}' 님이 삭제되었습니다.")
            except Exception as err:
                st.error(f"❌ 삭제 실패: {format_api_error(err)}")


# ==========================================
# 7. 메인 화면 렌더링
# ==========================================
if st.session_state["current_menu"] == "🏫 반":
    st.markdown(
        f"<div class='summary-strip'>"
        f"<div class='summary-chip'>학생 <b>{st_count + new_count}</b><span style='color:#64748b;font-size:0.76rem;'> (새{new_count})</span></div>"
        f"<div class='summary-chip'>교사·교역 <b>{tc_count + ps_count}</b></div>"
        f"<div class='summary-chip'>비활성 <b>{total_inact}</b></div>"
        f"<div class='summary-chip highlight'>활동총합 <b>{active_sum_calc}</b></div></div>",
        unsafe_allow_html=True,
    )

    h1, h2 = st.columns([2.2, 1.2], gap="small")
    h1.markdown("#### 🏫 반별 명단 및 반편성")
    h2.button("✅ 출석체크", type="primary", use_container_width=True, on_click=switch_menu_callback, args=("✅ 출석", "전체보기"))

    existing_classes_sorted = sorted([str(c) for c in df[class_col].unique() if safe_str(c)], key=class_sort_key)
    class_display_map = {c: get_class_display_title(c, df, class_col) for c in existing_classes_sorted}

    fc1, fc2, fc3, fc4 = st.columns([2.0, 1.5, 0.9, 1.1], gap="small")
    search_query = fc1.text_input("🔍 검색", placeholder="이름, 직책, 담당반, 학교 검색")
    sel_class_view = fc2.selectbox("반 선택", ["전체반"] + existing_classes_sorted, format_func=lambda x: "전체반" if x == "전체반" else class_display_map.get(x, x))
    pc_cols = fc3.selectbox("PC 열 수", [4, 5], index=0 if st.session_state["pc_grid_cols"] == 4 else 1)
    st.session_state["pc_grid_cols"] = pc_cols
    show_inactive_class = fc4.toggle("비활성 표시", value=False)

    with st.expander("🛠️ 반편성 / 담임·보조·직책 일괄 지정"):
        tab_hr, tab_assign, tab_rename = st.tabs(["🧑‍🏫 담임·보조·직책 일괄 지정", "👥 인원 반편성 이동", "✏️ 반 이름 수정"])
        with tab_hr:
            st.caption("선생님은 '선생님' 그룹에 모아두고, 아래에서 직책·담당반·역할(담임/보조)을 한 번에 저장하세요.")
            staff_hr = df[(df["role"].isin(["teacher", "pastor"])) & (~df["is_inactive"])].copy()
            if not staff_hr.empty:
                staff_hr["_s"] = staff_hr.apply(get_teacher_sort_tuple, axis=1)
                staff_hr = staff_hr.sort_values(by="_s")
                hr_cls_opts = ["없음"] + student_class_choices
                with st.form(f"batch_hr_{current_year}"):
                    hr_updates = {}
                    for _, tr in staff_hr.iterrows():
                        rid = int(tr["sheet_row"])
                        c_pos = safe_str(tr.get("staff_pos", "")) or "없음"
                        c_ac = safe_str(tr.get("assigned_class", "")) or "없음"
                        c_ar = safe_str(tr.get("assigned_role", "담임"))
                        p_opts = STAFF_POSITIONS + ([c_pos] if c_pos not in STAFF_POSITIONS else [])
                        ac_o = hr_cls_opts + ([c_ac] if c_ac not in hr_cls_opts else [])
                        r1, r2, r3, r4 = st.columns([1.4, 1.1, 1.1, 0.9], gap="small")
                        r1.markdown(f"<div style='padding-top:9px; font-weight:700;'>🧑‍🏫 {esc(tr['이름'])}</div>", unsafe_allow_html=True)
                        sp = r2.selectbox("직책", p_opts, index=p_opts.index(c_pos), label_visibility="collapsed", key=f"hp_{current_year}_{rid}")
                        sa = r3.selectbox("담당반", ac_o, index=ac_o.index(c_ac), label_visibility="collapsed", key=f"ha_{current_year}_{rid}")
                        sr = r4.selectbox("역할", ["담임", "보조"], index=1 if c_ar == "보조" else 0, label_visibility="collapsed", key=f"hr_{current_year}_{rid}")
                        hr_updates[rid] = ("" if sp == "없음" else sp, format_assigned_storage(sa, sr))
                    if st.form_submit_button("💾 직책·담당반 일괄 저장", type="primary", use_container_width=True):
                        try:
                            with st.spinner("저장 중..."):
                                ah = ensure_roster_columns(ws, safe_get_headers(ws, headers), ["직책", "담당반"])
                                pi, ai = ah.index("직책") + 1, ah.index("담당반") + 1
                                cells = []
                                for rid, (pv, av) in hr_updates.items():
                                    cells.append(gspread.Cell(rid, pi, pv))
                                    cells.append(gspread.Cell(rid, ai, av))
                                chunked_update(ws, cells)
                            finish_and_return("✅ 선생님 직책 및 담당반(담임/보조)이 저장되었습니다!")
                        except Exception as err:
                            st.error(f"❌ 저장 실패: {format_api_error(err)}")
            else:
                st.info("등록된 활성 선생님/교역자가 없습니다.")

        with tab_assign:
            all_opts = df.apply(lambda r: f"[{safe_str(r.get(class_col, ''))}] {safe_str(r.get('이름', ''))} ({r['role_label']}) (행{r['sheet_row']})", axis=1).tolist()
            sel_tgts = st.multiselect("대상 선택", all_opts)
            bc1, bc2 = st.columns(2, gap="small")
            tc_ch = bc1.selectbox("배정 반/그룹", base_class_choices + ["✏️ 직접 입력"])
            tc_txt = bc2.text_input("직접 입력", placeholder="예: 1-1 또는 선생님") if tc_ch == "✏️ 직접 입력" else ""
            final_tc = tc_txt.strip() if tc_ch == "✏️ 직접 입력" else tc_ch
            if st.button("📌 선택 인원 이동 적용", type="primary", use_container_width=True):
                if not sel_tgts or not final_tc:
                    st.error("대상과 반을 선택해주세요.")
                else:
                    try:
                        with st.spinner("반편성 반영 중..."):
                            ah = safe_get_headers(ws, headers)
                            cells = []
                            for ls in sel_tgts:
                                m = re.search(r"\(행(\d+)\)$", ls)
                                if m:
                                    for ck in ["학년(담임)", "반"]:
                                        if ck in ah:
                                            cells.append(gspread.Cell(int(m.group(1)), ah.index(ck) + 1, final_tc))
                            chunked_update(ws, cells)
                        finish_and_return(f"✅ {len(sel_tgts)}명 → '{final_tc}' 이동 완료!")
                    except Exception as err:
                        st.error(f"❌ 오류: {format_api_error(err)}")

        with tab_rename:
            rn1, rn2 = st.columns(2, gap="small")
            src_c = rn1.selectbox("기존 반", existing_classes_sorted, key="rn_src")
            dst_c = rn2.text_input("새 반 이름", value=src_c, key="rn_dst")
            if st.button("💾 반 이름 변경", type="primary", use_container_width=True):
                if dst_c.strip():
                    try:
                        with st.spinner("수정 중..."):
                            rows = df[df[class_col] == src_c]["sheet_row"].tolist()
                            ah = safe_get_headers(ws, headers)
                            chunked_update(ws, [gspread.Cell(int(ri), ah.index(ck) + 1, dst_c.strip()) for ri in rows for ck in ["학년(담임)", "반"] if ck in ah])
                        finish_and_return(f"✅ '{src_c}' → '{dst_c.strip()}' 변경 완료!")
                    except Exception as err:
                        st.error(f"❌ 오류: {format_api_error(err)}")

    all_classes = existing_classes_sorted if sel_class_view == "전체반" else [sel_class_view]
    for cls_idx, cls_name in enumerate(all_classes):
        cls_str = str(cls_name)
        is_staff_grp = is_staff_group_name(cls_str)
        cls_title = class_display_map.get(cls_str, cls_str)

        group = df[df[class_col] == cls_str].copy()
        if not show_inactive_class:
            group = group[~group["is_inactive"]]
        if search_query:
            q = search_query.strip()
            sch = group["학교"] if "학교" in group.columns else pd.Series([""] * len(group), index=group.index)
            group = group[
                group["이름"].astype(str).str.contains(q, case=False, na=False)
                | group["combined_memo"].astype(str).str.contains(q, case=False, na=False)
                | group["staff_pos"].astype(str).str.contains(q, case=False, na=False)
                | group["assigned_class"].astype(str).str.contains(q, case=False, na=False)
                | sch.astype(str).str.contains(q, case=False, na=False)
            ]
        if group.empty:
            continue

        if is_staff_grp:
            group["_s"] = group.apply(get_teacher_sort_tuple, axis=1)
        else:
            group["_s"] = group.apply(
                lambda r: (9, 99, 99, 99, 9, safe_str(r["이름"])) if r["is_inactive"]
                else (get_teacher_sort_tuple(r) if r["role"] in ("teacher", "pastor") else (4 if r["is_new_friend"] else 5, 0, 0, 0, 0, safe_str(r["이름"]))),
                axis=1,
            )
        group = group.sort_values(by="_s")

        cnt_lbl = f"활성 {len(group[~group['is_inactive']])}명" if is_staff_grp else f"학생 {len(group[(~group['is_inactive']) & (group['role'] == 'student')])}명"

        ext_teachers = []
        if not is_staff_grp and not search_query:
            in_rows = set(group["sheet_row"].astype(int).tolist())
            ext_teachers = [t for t in get_teachers_for_class(cls_str, df, class_col) if int(t["sheet_row"]) not in in_rows]

        with st.container(border=True):
            st.markdown('<div class="class-group-box"></div>', unsafe_allow_html=True)
            st.markdown(f"<div class='class-header'>{esc(cls_title)} <span style='font-size:0.84rem; font-weight:600;'>({cnt_lbl})</span></div>", unsafe_allow_html=True)

            # 반 상단 담임 / 보조선생님 미니 카드
            if ext_teachers:
                hr_cols = st.columns(min(pc_cols, max(1, len(ext_teachers))), gap="small")
                for hi, td in enumerate(ext_teachers):
                    pu = normalize_media_url(td.get("사진", ""))
                    is_sub = td.get("assigned_role") == "보조"
                    t_icon = "✝️" if td.get("role") == "pastor" else "🧑‍🏫"
                    pos_b = f"<span class='badge-pos'>{esc(td['staff_pos'])}</span>" if safe_str(td.get("staff_pos", "")) else ""
                    role_b = "<span class='badge-sub'>보조</span>" if is_sub else "<span class='badge-hr'>담임</span>"
                    with hr_cols[hi % len(hr_cols)]:
                        with st.container(border=True):
                            st.markdown(f'<div class="compact-member-card {"assist-card" if is_sub else "homeroom-card"}"></div>', unsafe_allow_html=True)
                            hc1, hc2, hc3 = st.columns([1.2, 3.3, 0.9], gap="small")
                            with hc1:
                                av = f'<img src="{pu}" loading="lazy" class="simple-avatar">' if pu.startswith("http") else f'<div class="simple-avatar-icon">{t_icon}</div>'
                                st.markdown(f"<div class='member-photo-col'>{av}</div>", unsafe_allow_html=True)
                            with hc2:
                                st.markdown(f"<div class='member-name-line'><b>{esc(td['이름'])}</b>{role_b}{pos_b}</div>", unsafe_allow_html=True)
                            with hc3:
                                if st.button("✏️", key=f"bhr_{current_year}_{cls_idx}_{td['sheet_row']}", help="정보 수정"):
                                    edit_student_dialog(td)

            # PC 4~5열 / 모바일 자동 1열 카드 렌더링
            members = list(group.iterrows())
            for i in range(0, len(members), pc_cols):
                cols = st.columns(pc_cols, gap="small")
                for j in range(pc_cols):
                    if i + j < len(members):
                        _, r = members[i + j]
                        inact = r["is_inactive"]
                        icon = "🚫" if inact else ("✝️" if r["role"] == "pastor" else "🧑‍🏫" if r["role"] == "teacher" else "🌱" if r["is_new_friend"] else "👤")
                        pu = normalize_media_url(r.get("사진", ""))
                        nm_html = f"<del style='color:#888; font-weight:700;'>{esc(r['이름'])}</del>" if inact else f"<b>{esc(r['이름'])}</b>"

                        badges = ""
                        if not inact:
                            if safe_str(r.get("staff_pos", "")):
                                badges += f"<span class='badge-pos'>{esc(r['staff_pos'])}</span>"
                            if is_staff_grp and safe_str(r.get("assigned_class", "")):
                                ar = r["assigned_role"] or "담임"
                                b_cls = "badge-cls-sub" if ar == "보조" else "badge-cls"
                                badges += f"<span class='{b_cls}'>{esc(r['assigned_class'])} {esc(ar)}</span>"
                            elif not is_staff_grp and r["role_label"] != "학생":
                                badges += f"<span class='badge-cls'>{esc(r['role_label'])}</span>"
                        under_html = f"<div class='photo-under-badge'>{esc(r['inactive_text'])}</div>" if inact else ""

                        with cols[j]:
                            with st.container(border=True):
                                st.markdown('<div class="compact-member-card"></div>', unsafe_allow_html=True)
                                c_p, c_n, c_a = st.columns([1.2, 3.3, 0.9], gap="small")
                                with c_p:
                                    av = f'<img src="{pu}" loading="lazy" class="simple-avatar">' if pu.startswith("http") else f'<div class="simple-avatar-icon">{icon}</div>'
                                    st.markdown(f"<div class='member-photo-col'>{av}{under_html}</div>", unsafe_allow_html=True)
                                with c_n:
                                    st.markdown(f"<div class='member-name-line'>{nm_html}{badges}</div>", unsafe_allow_html=True)
                                with c_a:
                                    if st.button("✏️", key=f"bd_{current_year}_{r['sheet_row']}", help="상세 및 수정"):
                                        edit_student_dialog(r.to_dict())

            if not is_staff_grp:
                with st.expander(f"➕ '{cls_title}' 새친구 빠른 추가"):
                    with st.form(f"qa_{current_year}_{cls_idx}"):
                        qn, qb = st.columns([3, 2], gap="small")
                        new_n = qn.text_input("이름", placeholder="새친구 이름", label_visibility="collapsed")
                        new_bd = qb.date_input("생일", value=datetime.date(2020, 1, 1), min_value=datetime.date(1950, 1, 1), label_visibility="collapsed").strftime("%Y-%m-%d")
                        if st.form_submit_button("등록", type="primary", use_container_width=True):
                            if not new_n.strip():
                                st.error("이름을 입력해주세요.")
                            else:
                                try:
                                    with st.spinner("등록 중..."):
                                        append_member_record(ws, headers, {"이름": new_n.strip(), "소속": cls_str, "구분": "새친구", "생년월일": new_bd})
                                    finish_and_return(f"✅ '{new_n.strip()}' 새친구 등록 완료!")
                                except Exception as err:
                                    st.error(f"❌ 등록 실패: {format_api_error(err)}")

elif st.session_state["current_menu"] == "✅ 출석":
    st.markdown(f"#### ✅ {current_year}년 주간 출석 체크")
    att_classes = sorted([str(c) for c in df[class_col].unique() if safe_str(c)], key=class_sort_key)
    att_map = {c: get_class_display_title(c, df, class_col) for c in att_classes}
    att_opts = ["전체보기"] + att_classes
    def_ci = att_opts.index(st.session_state["att_focus_class"]) if st.session_state["att_focus_class"] in att_opts else 0

    with st.container(border=True):
        c1, c2 = st.columns(2, gap="small")
        with c1:
            sel_w_raw = st.selectbox("출석 주차 / 기준일", extended_weeks_list, index=calc_current_week_num(start_date) - 1, format_func=lambda x: week_display_map.get(x, x))
            if sel_w_raw == "✏️ 직접 입력 (새 날짜)":
                target_date = st.date_input("새 날짜 선택", datetime.date.today())
                sel_w = target_date.strftime("%Y-%m-%d")
            else:
                sel_w, target_date = sel_w_raw, get_date_from_week_str(sel_w_raw)
        with c2:
            sel_class = st.selectbox("반 필터", att_opts, index=def_ci, format_func=lambda x: "전체보기" if x == "전체보기" else att_map.get(x, x))
            st.session_state["att_focus_class"] = sel_class
            show_inact_att = st.checkbox("👀 비활성 포함 표시", value=False)

    att_df = df.copy() if show_inact_att else df[df.apply(lambda r: is_enrolled_at_date(r, target_date), axis=1)].copy()
    if sel_class != "전체보기":
        att_df = att_df[att_df[class_col] == sel_class]
    if sel_w not in att_df.columns:
        att_df[sel_w] = ""

    ui_s, ui_t = att_df[att_df["role"] == "student"], att_df[att_df["role"].isin(["teacher", "pastor"])]
    s_p = len(ui_s[ui_s[sel_w].astype(str).str.strip() == "1"])
    t_p = len(ui_t[ui_t[sel_w].astype(str).str.strip() == "1"])

    saved_guest, saved_note, saved_event = 0, "", ""
    if not df_stat.empty and "주차" in df_stat.columns:
        mt = df_stat[df_stat["주차"] == sel_w]
        if not mt.empty:
            saved_guest = parse_int_safe(mt.iloc[0].get("추가", mt.iloc[0].get("새친구추가예배", 0)))
            saved_event = safe_str(mt.iloc[0].get("행사명", ""))
            saved_note = safe_str(mt.iloc[0].get("비고", mt.iloc[0].get("내용(비고)", "")))

    st.markdown(
        f"<div class='summary-strip'>"
        f"<div class='summary-chip'>학생 <b>{s_p}</b>/{len(ui_s)}</div>"
        f"<div class='summary-chip'>교사 <b>{t_p}</b>/{len(ui_t)}</div>"
        f"<div class='summary-chip'>유년부합 <b>{s_p + saved_guest}</b></div>"
        f"<div class='summary-chip highlight'>총합 <b>{s_p + saved_guest + t_p}</b></div></div>",
        unsafe_allow_html=True,
    )

    with st.expander("🛠️ 추가 입력 (행사명 / 추가인원 / 비고)", expanded=bool(saved_event or saved_note or saved_guest)):
        e1, e2, e3 = st.columns([1, 2, 2], gap="small")
        guest_in = e1.number_input("🎉 추가 인원", min_value=0, value=saved_guest)
        event_text = e2.text_input("📢 행사명", value=saved_event)
        custom_note = e3.text_input("📝 비고", value=saved_note)
        is_skip = st.toggle("⚠️ 예배 휴강(전체 결석 처리)")

    pc_att_cols = int(st.session_state.get("pc_grid_cols", 5))
    with st.form(f"att_form_{current_year}"):
        new_att = {}
        if not is_skip:
            grouped = att_df.groupby(class_col)
            for grp_nm in sorted(grouped.groups.keys(), key=class_sort_key):
                g_str = str(grp_nm)
                is_sg = is_staff_group_name(g_str)
                st.markdown(f"<div class='class-header'>🏷️ {esc(att_map.get(g_str, g_str))}</div>", unsafe_allow_html=True)
                gdf = grouped.get_group(grp_nm).copy()
                if is_sg:
                    gdf["_s"] = gdf.apply(get_teacher_sort_tuple, axis=1)
                    gdf = gdf.sort_values(by="_s")
                else:
                    gdf = gdf.sort_values(by=["이름"])
                slist = list(gdf.iterrows())
                for i in range(0, len(slist), pc_att_cols):
                    cols = st.columns(pc_att_cols, gap="small")
                    for j in range(pc_att_cols):
                        if i + j < len(slist):
                            _, row = slist[i + j]
                            inact_f = row["is_inactive"]
                            icon = "🚫" if inact_f else ("✝️" if row["role"] == "pastor" else "🧑‍🏫" if row["role"] == "teacher" else "🌱" if row["is_new_friend"] else "👤")
                            pu = normalize_media_url(row.get("사진", ""))
                            under = f"<div class='photo-under-badge'>{esc(row['inactive_text'])}</div>" if inact_f else ""

                            tags = [x for x in [safe_str(row.get("staff_pos", "")), f"{row['assigned_class']}{row['assigned_role']}" if (is_sg and safe_str(row.get("assigned_class", ""))) else ""] if x]
                            tgl_lbl = f"{row['이름']} ({'·'.join(tags)})" if tags else safe_str(row["이름"])

                            with cols[j]:
                                with st.container(border=True):
                                    st.markdown('<div class="compact-member-card attendance-card"></div>', unsafe_allow_html=True)
                                    ci, ct = st.columns([1.2, 4.0], gap="small")
                                    with ci:
                                        av = f'<img src="{pu}" loading="lazy" class="simple-avatar">' if pu.startswith("http") else f'<div class="simple-avatar-icon">{icon}</div>'
                                        st.markdown(f"<div class='member-photo-col'>{av}{under}</div>", unsafe_allow_html=True)
                                    with ct:
                                        new_att[str(row["sheet_row"])] = st.toggle(tgl_lbl, value=(str(row.get(sel_w, "")).strip() == "1"), key=f"tgl_{current_year}_{row['sheet_row']}_{sel_w}")

        if st.form_submit_button("💾 출석 저장 및 통계 반영", type="primary", use_container_width=True):
            try:
                with st.spinner("저장 중..."):
                    ah = safe_get_headers(ws, headers)
                    tc = ah.index(sel_w) + 1 if sel_w in ah else len(ah) + 1
                    if sel_w not in ah:
                        ensure_sheet_cols(ws, tc)
                        gs_retry(ws.update_cell, 1, tc, sel_w)
                    if not is_skip and new_att:
                        chunked_update(ws, [gspread.Cell(int(rs), tc, "1" if v else "") for rs, v in new_att.items()])

                    vdf = df[df.apply(lambda r: is_enrolled_at_date(r, target_date), axis=1)].copy()
                    if sel_w not in vdf.columns:
                        vdf[sel_w] = ""
                    if is_skip:
                        save_s, save_t = 0, 0
                    else:
                        for rs, v in new_att.items():
                            vdf.loc[vdf["sheet_row"] == int(rs), sel_w] = "1" if v else ""
                        save_s = len(vdf[(vdf["role"] == "student") & (vdf[sel_w].astype(str).str.strip() == "1")])
                        save_t = len(vdf[(vdf["role"].isin(["teacher", "pastor"])) & (vdf[sel_w].astype(str).str.strip() == "1")])

                    sh_cols = safe_get_headers(ws_stat, list(df_stat.columns) if not df_stat.empty else [])
                    norm = lambda x: re.sub(r"\s+", "", str(x))
                    hmap = {norm(h): i for i, h in enumerate(sh_cols)}
                    req_h = ["주차", "행사명", "유년부 재적", "유년부 출석", "추가", "유년부 합계", "교사재적", "교사출석", "총합", "비고", "업데이트일시"]
                    miss = [h for h in req_h if norm(h) not in hmap]
                    if miss:
                        sc = len(sh_cols) + 1
                        ensure_sheet_cols(ws_stat, sc + len(miss))
                        chunked_update(ws_stat, [gspread.Cell(1, sc + i, mh) for i, mh in enumerate(miss)])
                        for mh in miss:
                            sh_cols.append(mh)
                            hmap[norm(mh)] = len(sh_cols) - 1

                    nrow = [""] * len(sh_cols)
                    vmap = {
                        norm("주차"): sel_w, norm("행사명"): event_text,
                        norm("유년부 재적"): len(vdf[vdf["role"] == "student"]), norm("유년부 출석"): save_s,
                        norm("추가"): guest_in, norm("유년부 합계"): save_s + guest_in,
                        norm("교사재적"): len(vdf[vdf["role"].isin(["teacher", "pastor"])]), norm("교사출석"): save_t,
                        norm("총합"): save_s + guest_in + save_t, norm("비고"): custom_note,
                        norm("업데이트일시"): str(datetime.datetime.now()),
                    }
                    for k, v in vmap.items():
                        if k in hmap:
                            nrow[hmap[k]] = v
                    ms = df_stat[df_stat["주차"] == sel_w] if not df_stat.empty and "주차" in df_stat.columns else pd.DataFrame()
                    if not ms.empty:
                        ri = int(ms.iloc[0]["sheet_row"])
                        chunked_update(ws_stat, [gspread.Cell(ri, ci + 1, str(val)) for ci, val in enumerate(nrow)])
                    else:
                        gs_retry(ws_stat.append_row, [str(v) for v in nrow])
                finish_and_return(f"✅ {sel_w} 출석 및 통계 저장 완료!")
            except Exception as err:
                st.error(f"❌ 출석 저장 실패: {format_api_error(err)}")

elif st.session_state["current_menu"] == "📋 교적부 관리":
    st.markdown(f"#### 📋 {current_year}년 교적부 관리")
    m_sub = render_sub_radio("m_sub", ["👀 전체보기", "➕ 인원추가"])
    if m_sub == "👀 전체보기":
        mcnt = int((df["사진"].apply(lambda x: safe_str(x).startswith("http"))).sum())
        with st.expander(f"🖼️ 기존 사진 연결 현황 ({mcnt}/{len(df)}명)", expanded=False):
            if st.button("💾 연결된 사진 URL 시트에 반영", use_container_width=True, type="primary"):
                try:
                    with st.spinner("저장 중..."):
                        ah = ensure_roster_columns(ws, safe_get_headers(ws, headers), ["사진"])
                        pi = ah.index("사진") + 1
                        chunked_update(ws, [gspread.Cell(int(r["sheet_row"]), pi, safe_str(r.get("사진", ""))) for _, r in df.iterrows() if safe_str(r.get("사진", "")).startswith("http")])
                    finish_and_return("✅ 사진 URL 시트 반영 완료!")
                except Exception as err:
                    st.error(f"❌ 실패: {format_api_error(err)}")
        st.dataframe(df[available_cols], use_container_width=True, hide_index=True)
    else:
        st.markdown("##### ✨ 새 인원 / 선생님 등록")
        fields, media_info = render_streamlined_member_form("add", f"add_{current_year}")
        if fields:
            staged_p, p_key = media_info
            try:
                with st.spinner("등록 중..."):
                    append_member_record(ws, headers, fields, staged_photo=staged_p)
                finish_and_return(f"✅ '{fields['이름']}' 등록 완료!", "m_sub", "👀 전체보기", reset_media_keys=p_key)
            except Exception as err:
                st.error(f"❌ 등록 실패: {format_api_error(err)}")

elif st.session_state["current_menu"] == "🌱 새친구":
    st.markdown(f"#### 🌱 {current_year}년 새친구 명단")
    news = df[df["is_new_friend"] & (~df["is_inactive"])]
    st.dataframe(news[available_cols], use_container_width=True, hide_index=True) if not news.empty else st.info("등록된 새친구가 없습니다.")

elif st.session_state["current_menu"] == "🎂 생일":
    st.markdown(f"#### 🎂 {current_year}년 월별 생일 명단")
    b_map = {i: [] for i in range(1, 13)}
    for _, r in df[~df["is_inactive"]].iterrows():
        b = safe_str(r.get("생년월일", "")).replace(".", "-").replace("/", "-")
        if "-" in b and len(b.split("-")) == 3:
            try:
                m, d = int(b.split("-")[1]), int(b.split("-")[2])
                if 1 <= m <= 12 and 1 <= d <= 31:
                    if r["role"] in ("teacher", "pastor"):
                        ctag = " ".join([x for x in [safe_str(r["staff_pos"]), f"{r['assigned_class']}{r['assigned_role']}" if safe_str(r["assigned_class"]) else ""] if x]) or base_class_code(r[class_col])
                    else:
                        ctag = base_class_code(r[class_col])
                    b_map[m].append({"name": r["이름"], "class": ctag, "day": d, "role": r["role"]})
            except Exception:
                pass
    cm = datetime.date.today().month
    for ri in range(4):
        cols = st.columns(3, gap="small")
        for ci in range(3):
            m = ri * 3 + ci + 1
            with cols[ci]:
                with st.container(border=True):
                    bdg = " <span style='font-size:0.74rem; background:#dbeafe; color:#1d4ed8; padding:2px 6px; border-radius:999px;'>이번 달</span>" if m == cm else ""
                    st.markdown(f"<h5 style='color:#0366d6; margin:0 0 6px;'>📅 {m}월{bdg}</h5>", unsafe_allow_html=True)
                    if b_map[m]:
                        for p in sorted(b_map[m], key=lambda x: x["day"]):
                            nd = f"<span style='color:#2E7D32;'>✝️ <b>{esc(p['name'])}</b></span>" if p["role"] == "pastor" else (f"<span style='color:#E91E63;'>🧑‍🏫 <b>{esc(p['name'])}</b></span>" if p["role"] == "teacher" else f"<span>🎈 <b>{esc(p['name'])}</b></span>")
                            st.markdown(f"<div style='display:flex; justify-content:space-between; margin-bottom:4px; border-bottom:1px dashed #eef2f6;'><span>{nd} <span style='font-size:0.8rem; color:gray;'>({esc(p['class'])})</span></span><strong style='color:#e65100;'>{p['day']}일</strong></div>", unsafe_allow_html=True)
                    else:
                        st.markdown("<div style='text-align:center; color:#bbb; padding:6px 0;'>생일자 없음</div>", unsafe_allow_html=True)

elif st.session_state["current_menu"] == "🙏 기도순서":
    st.markdown(f"#### 🙏 {current_year}년 예배 기도순서")
    df_p_calc = pd.DataFrame()
    if not df_p.empty and "날짜" in df_p.columns:
        df_p_calc = df_p.copy()
        df_p_calc["날짜_sort"] = df_p_calc["날짜"].apply(parse_date_for_sort)
        df_p_calc["날짜_dt"] = pd.to_datetime(df_p_calc["날짜"], errors="coerce")
        df_p_calc = df_p_calc.sort_values(by=["날짜_sort", "sheet_row"]).reset_index(drop=True)
        cmap = {
            safe_str(rm["이름"]).replace(" ", ""): (
                " ".join([x for x in [safe_str(rm["staff_pos"]), f"{rm['assigned_class']}{rm['assigned_role']}" if safe_str(rm["assigned_class"]) else ""] if x]) or safe_str(rm[class_col])
            ) for _, rm in df.iterrows()
        }
        df_p_calc["반"] = df_p_calc["이름"].apply(lambda x: cmap.get(safe_str(x).replace(" ", ""), "교역자/미등록"))
        df_p_calc["월그룹"] = df_p_calc["날짜_dt"].dt.strftime("%m월")
        ums = df_p_calc["월그룹"].dropna().unique()
        if len(ums) > 0:
            pg = st.columns(min(4, len(ums)), gap="small")
            for im, mv in enumerate(ums):
                with pg[im % len(pg)]:
                    with st.container(border=True):
                        st.markdown(f"<h5 style='color:#0366d6; margin:0 0 6px;'>✨ {mv}</h5>", unsafe_allow_html=True)
                        for _, rp in df_p_calc[df_p_calc["월그룹"] == mv].iterrows():
                            dt = f"{rp['날짜_dt'].day}일" if pd.notnull(rp["날짜_dt"]) else safe_str(rp.get("날짜", ""))
                            st.markdown(f"**{dt}** · {esc(rp['이름'])} <span style='font-size:0.8rem; color:gray;'>({esc(rp['반'])})</span>", unsafe_allow_html=True)
    else:
        st.info("등록된 기도순서가 없습니다.")

    st.divider()
    p_sub = render_sub_radio("p_sub", ["👀 보기", "➕ 등록", "📝 수정", "🚨 삭제"])
    if p_sub == "👀 보기" and not df_p_calc.empty:
        st.dataframe(df_p_calc[["날짜", "이름", "반", "비고"]], use_container_width=True, hide_index=True)
    elif p_sub == "➕ 등록":
        with st.form(f"add_p_{current_year}"):
            pd_in = st.date_input("기도 일자", datetime.date.today()).strftime("%Y-%m-%d")
            names = sorted(list(df["이름"].dropna().unique()))
            pn_in = st.selectbox("기도자 선택", names) if names else st.text_input("기도자")
            pm_in = st.text_input("비고")
            if st.form_submit_button("💾 저장 (날짜순 정렬)", type="primary", use_container_width=True):
                try:
                    with st.spinner("저장 중..."):
                        gs_retry(ws_p.append_row, [str(len(df_p) + 1), pd_in, pn_in, pm_in.strip()])
                        sync_sheet_sorted_by_date(ws_p, min_cols=4)
                    finish_and_return("✅ 기도순서 등록 완료!", "p_sub", "👀 보기")
                except Exception as err:
                    st.error(f"❌ 실패: {format_api_error(err)}")
    elif p_sub == "📝 수정" and not df_p_calc.empty:
        opts = ["선택"] + df_p_calc.apply(lambda r: f"[{r.get('날짜', '')}] {r.get('이름', '')}", axis=1).tolist()
        si = st.selectbox("수정 대상", range(len(opts)), format_func=lambda x: opts[x])
        if si > 0:
            tp = df_p_calc.iloc[si - 1]
            with st.form(f"ed_p_{tp['sheet_row']}"):
                ed = st.date_input("일자", parse_date_safe(tp.get("날짜", ""))).strftime("%Y-%m-%d")
                en = st.text_input("기도자", value=safe_str(tp.get("이름", "")))
                em = st.text_input("비고", value=safe_str(tp.get("비고", "")))
                if st.form_submit_button("💾 수정", type="primary", use_container_width=True):
                    try:
                        with st.spinner("수정 중..."):
                            ri = int(tp["sheet_row"])
                            chunked_update(ws_p, [gspread.Cell(ri, 2, ed), gspread.Cell(ri, 3, en.strip()), gspread.Cell(ri, 4, em.strip())])
                            sync_sheet_sorted_by_date(ws_p, min_cols=4)
                        finish_and_return("✅ 수정 완료!", "p_sub", "👀 보기")
                    except Exception as err:
                        st.error(f"❌ 실패: {format_api_error(err)}")
    elif p_sub == "🚨 삭제" and not df_p_calc.empty:
        opts = ["선택"] + df_p_calc.apply(lambda r: f"[{r.get('날짜', '')}] {r.get('이름', '')}", axis=1).tolist()
        si = st.selectbox("삭제 대상", range(len(opts)), format_func=lambda x: opts[x], key="del_p")
        if st.button("🚨 삭제 실행", type="primary", use_container_width=True) and si > 0:
            try:
                gs_retry(ws_p.delete_rows, int(df_p_calc.iloc[si - 1]["sheet_row"]))
                sync_sheet_sorted_by_date(ws_p, min_cols=4)
                finish_and_return("✅ 삭제 완료!", "p_sub", "👀 보기")
            except Exception as err:
                st.error(f"❌ 실패: {format_api_error(err)}")

elif st.session_state["current_menu"] == "📝 주보":
    st.markdown(f"#### 📝 {current_year}년 주보 조회 및 등록/수정")
    wc = st.selectbox("주보 주차", list(range(1, 53)), index=max(0, min(51, int(st.session_state["selected_bulletin_week"]) - 1)), format_func=lambda w: f"{w}주 ({(start_date + datetime.timedelta(days=(w - 1) * 7)).strftime('%Y-%m-%d')})")
    st.session_state["selected_bulletin_week"] = wc
    w_str, d_str = f"{wc}주", (start_date + datetime.timedelta(days=(wc - 1) * 7)).strftime("%Y-%m-%d")
    ex_b = df_b[df_b["주차"] == w_str] if not df_b.empty and "주차" in df_b.columns else pd.DataFrame()
    old1 = safe_str(ex_b.iloc[0].get("주보이미지1", "")) if not ex_b.empty else ""
    old2 = safe_str(ex_b.iloc[0].get("주보이미지2", "")) if not ex_b.empty else ""
    oldm = safe_str(ex_b.iloc[0].get("비고", "")) if not ex_b.empty else ""

    bv, be = st.columns([1.2, 1], gap="medium")
    with bv:
        with st.container(border=True):
            st.markdown(f"##### 👀 {w_str} ({d_str}) 주보")
            if oldm:
                st.info(f"📝 비고: {oldm}")
            t1, t2 = st.tabs(["앞면 (1쪽)", "뒷면 (2쪽)"])
            for tb, u, lb in [(t1, old1, "앞면"), (t2, old2, "뒷면")]:
                with tb:
                    cu = normalize_media_url(u)
                    st.markdown(f"<a href='{cu}' target='_blank'><img src='{cu}' class='media-thumb' style='max-height:60vh; margin:auto; display:block;'></a>", unsafe_allow_html=True) if cu.startswith("http") else st.caption(f"등록된 {lb} 없음")
    with be:
        with st.container(border=True):
            st.markdown(f"##### ✏️ {w_str} 주보 등록/수정")
            k1, k2 = f"b1_{current_year}_{w_str}", f"b2_{current_year}_{w_str}"
            sb1 = photo_picker_stable("📎 앞면 (1쪽)", "앞면 촬영", k1)
            sb2 = photo_picker_stable("📎 뒷면 (2쪽)", "뒷면 촬영", k2)
            with st.form(f"bf_{current_year}_{w_str}"):
                mi = st.text_input("📝 비고", value=oldm)
                if st.form_submit_button("💾 주보 저장", type="primary", use_container_width=True):
                    try:
                        with st.spinner("저장 중..."):
                            u1 = (upload_staged_media(sb1, f"{current_year}_주보_{w_str}_1") or old1) if sb1 else old1
                            u2 = (upload_staged_media(sb2, f"{current_year}_주보_{w_str}_2") or old2) if sb2 else old2
                            now_s = str(datetime.datetime.now())
                            if not ex_b.empty:
                                ri = int(ex_b.iloc[0]["sheet_row"])
                                chunked_update(ws_b, [gspread.Cell(ri, 3, u1), gspread.Cell(ri, 4, u2), gspread.Cell(ri, 5, mi.strip()), gspread.Cell(ri, 6, now_s)])
                            else:
                                gs_retry(ws_b.append_row, [w_str, d_str, u1, u2, mi.strip(), now_s])
                        finish_and_return(f"✅ {w_str} 주보 저장 완료!", reset_media_keys=[k1, k2])
                    except Exception as err:
                        st.error(f"❌ 실패: {format_api_error(err)}")
            if not ex_b.empty and st.button("🗑️ 이 주차 주보 삭제", use_container_width=True, key=f"delb_{w_str}"):
                try:
                    gs_retry(ws_b.delete_rows, int(ex_b.iloc[0]["sheet_row"]))
                    finish_and_return(f"🗑️ {w_str} 주보 삭제 완료!")
                except Exception as err:
                    st.error(f"❌ 실패: {format_api_error(err)}")

elif st.session_state["current_menu"] == "⚙️ 행사":
    st.markdown(f"#### ⚙️ {current_year}년 행사 기록")
    e_sub = render_sub_radio("e_sub", ["📂 보기 및 PDF", "➕ 등록", "📝 수정", "🚨 삭제"])

    def get_pu(row_obj, n):
        k = f"사진{n}"
        if k in row_obj and safe_str(row_obj.get(k, "")):
            return safe_str(row_obj.get(k, ""))
        for rk in row_obj.keys():
            if re.sub(r"\s+", "", str(rk)) == k:
                return safe_str(row_obj.get(rk, ""))
        return ""

    def fmt_ev(rid):
        if rid == "선택":
            return "선택"
        m = df_act[df_act["sheet_row"] == rid]
        return f"{safe_str(m.iloc[0].get('날짜', ''))} | {safe_str(m.iloc[0].get('활동명', ''))}" if not m.empty else "알 수 없음"

    sorted_act = pd.DataFrame()
    if not df_act.empty and "날짜" in df_act.columns:
        sorted_act = df_act.copy()
        sorted_act["sd"] = sorted_act["날짜"].apply(parse_date_for_sort)
        sorted_act = sorted_act.sort_values(by=["sd", "sheet_row"]).reset_index(drop=True)

    if e_sub == "📂 보기 및 PDF":
        if not sorted_act.empty:
            st.download_button(
                "📄 전체 행사 A4 보고서 다운로드 (1월→12월 · 행사당 1페이지)",
                data=build_event_a4_html(sorted_act, f"{current_year}년 슈팅스타 유년부 행사 보고서", get_pu, True).encode("utf-8"),
                file_name=f"{current_year}_행사기록_A4보고서.html", mime="text/html", use_container_width=True, type="primary",
            )
            for idx_r, row in sorted_act.iterrows():
                ed, en = safe_str(row.get("날짜", "")), safe_str(row.get("활동명", ""))
                with st.expander(f"📅 {ed} | {en}"):
                    if safe_str(row.get("세부내용", "")):
                        st.write(f"**내용**: {safe_str(row.get('세부내용', ''))}")
                    if safe_str(row.get("공지사항", "")):
                        st.markdown(f"<span style='color:#d32f2f; font-weight:700;'>공지:</span> {esc(row.get('공지사항', ''))}", unsafe_allow_html=True)
                    urls = [get_pu(row, i) for i in range(1, 16) if get_pu(row, i).startswith("http")]
                    if urls:
                        imgs, vids = [], []
                        for u in urls:
                            cu = normalize_media_url(u)
                            if is_video_url(u):
                                mi = re.search(r"/d/([a-zA-Z0-9_-]+)", cu) or re.search(r"id=([a-zA-Z0-9_-]+)", cu)
                                vids.append(f'<div class="video-box"><iframe src="https://drive.google.com/file/d/{mi.group(1)}/preview" allow="autoplay"></iframe></div>' if mi else f'<div class="video-box"><video src="{cu}" controls playsinline></video></div>')
                            else:
                                imgs.append(f'<a href="{cu}" target="_blank" class="event-photo-tile"><img src="{cu}" loading="lazy"></a>')
                        st.markdown((f'<div class="event-photo-grid">{"".join(imgs)}</div>' if imgs else "") + "".join(vids), unsafe_allow_html=True)
                    sfn = re.sub(r"[^a-zA-Z0-9ㄱ-ㅣ가-힣_-]", "_", f"{ed}_{en}") or f"event_{idx_r + 1}"
                    st.download_button("🖨️ 이 행사만 A4 보고서 저장 (HTML)", data=build_event_a4_html(sorted_act.iloc[[idx_r]], f"{ed} {en}", get_pu, False).encode("utf-8"), file_name=f"{sfn}.html", mime="text/html", key=f"dls_{row['sheet_row']}", use_container_width=True)
        else:
            st.info("등록된 행사가 없습니다.")

    elif e_sub == "➕ 등록":
        ek = f"ne_{current_year}"
        s_med = photo_picker_stable("📎 사진/동영상 (최대 15개)", "행사 사진 촬영", ek, multiple=True)
        with st.form(f"nef_{current_year}"):
            ad = st.date_input("날짜", datetime.date.today())
            at = st.text_input("행사명 (필수)")
            ac = st.text_area("내용")
            an = st.text_input("공지사항")
            if st.form_submit_button("💾 행사 저장", type="primary", use_container_width=True):
                if not at.strip():
                    st.error("행사명을 입력해주세요.")
                else:
                    try:
                        with st.spinner("저장 중..."):
                            urls = [""] * 15
                            for i, f in enumerate(s_med[:15]):
                                urls[i] = upload_staged_media(f, at)
                            ah = safe_get_headers(ws_act, list(df_act.columns) if not df_act.empty else [])
                            hm = {h: i for i, h in enumerate(ah)}
                            nr = [""] * len(ah)
                            for k, v in [("날짜", ad.strftime("%Y-%m-%d")), ("활동명", at.strip()), ("세부내용", ac), ("공지사항", an), ("등록일", str(datetime.datetime.now()))]:
                                if k in hm:
                                    nr[hm[k]] = v
                            for k in range(1, 16):
                                if f"사진{k}" in hm:
                                    nr[hm[f"사진{k}"]] = urls[k - 1]
                            gs_retry(ws_act.append_row, nr)
                        finish_and_return(f"✅ '{at.strip()}' 등록 완료!", "e_sub", "📂 보기 및 PDF", reset_media_keys=ek)
                    except Exception as err:
                        st.error(f"❌ 실패: {format_api_error(err)}")

    elif e_sub == "📝 수정" and not sorted_act.empty:
        se = st.selectbox("수정할 행사 (1월→12월 순)", ["선택"] + sorted_act["sheet_row"].tolist(), format_func=fmt_ev)
        if se != "선택":
            rid = int(se)
            te = df_act[df_act["sheet_row"] == rid].iloc[0]
            ex_u = [get_pu(te, i) for i in range(1, 16)]
            ek = f"ee_{current_year}_{rid}"
            s_add = photo_picker_stable("📎 사진/영상 추가", "사진 추가 촬영", ek, multiple=True)
            with st.form(f"eef_{rid}"):
                ed = st.date_input("날짜", value=parse_date_safe(te.get("날짜", "")))
                et = st.text_input("행사명", value=safe_str(te.get("활동명", "")))
                ec = st.text_area("내용", value=safe_str(te.get("세부내용", "")))
                en = st.text_input("공지", value=safe_str(te.get("공지사항", "")))
                dflags = [False] * 15
                reg_i = [i for i, u in enumerate(ex_u) if u.startswith("http")]
                if reg_i:
                    with st.expander(f"🖼️ 기존 첨부 관리 ({len(reg_i)}개)", expanded=False):
                        for i in reg_i:
                            p1, p2 = st.columns([1.2, 2.8], gap="small")
                            p1.markdown(f"<img src='{normalize_media_url(ex_u[i])}' style='width:100%; max-height:60px; object-fit:cover; border-radius:6px;'>", unsafe_allow_html=True) if not is_video_url(ex_u[i]) else p1.caption("🎬 동영상")
                            dflags[i] = p2.checkbox(f"{i + 1}번 삭제", key=f"dem_{rid}_{i}")
                if st.form_submit_button("📝 수정 저장", type="primary", use_container_width=True):
                    try:
                        with st.spinner("저장 중..."):
                            fu = ["" if dflags[i] else ex_u[i] for i in range(15)]
                            for f, si in zip(s_add, [i for i, u in enumerate(fu) if not u.startswith("http")]):
                                fu[si] = upload_staged_media(f, et) or fu[si]
                            ah = safe_get_headers(ws_act, list(df_act.columns))
                            um = {"날짜": ed.strftime("%Y-%m-%d"), "활동명": et.strip(), "세부내용": ec, "공지사항": en, **{f"사진{k}": fu[k - 1] for k in range(1, 16)}}
                            chunked_update(ws_act, [gspread.Cell(rid, ah.index(k) + 1, str(v)) for k, v in um.items() if k in ah])
                        finish_and_return(f"✅ '{et}' 수정 완료!", "e_sub", "📂 보기 및 PDF", reset_media_keys=ek)
                    except Exception as err:
                        st.error(f"❌ 실패: {format_api_error(err)}")

    elif e_sub == "🚨 삭제" and not sorted_act.empty:
        sd = st.selectbox("삭제할 행사", ["선택"] + sorted_act["sheet_row"].tolist(), format_func=fmt_ev, key="del_e")
        if st.button("🚨 삭제 실행", type="primary", use_container_width=True) and sd != "선택":
            try:
                gs_retry(ws_act.delete_rows, int(sd))
                finish_and_return("✅ 행사 삭제 완료!", "e_sub", "📂 보기 및 PDF")
            except Exception as err:
                st.error(f"❌ 실패: {format_api_error(err)}")

elif st.session_state["current_menu"] == "📊 통계":
    st.markdown(f"#### 📊 {current_year}년 통계 및 누적 출석")
    st.markdown(
        f"<div class='summary-strip'><div class='summary-chip'>재적학생 <b>{st_count + new_count}</b></div>"
        f"<div class='summary-chip'>교사·교역 <b>{tc_count + ps_count}</b></div>"
        f"<div class='summary-chip'>비활성 <b>{total_inact}</b></div>"
        f"<div class='summary-chip highlight'>활동총합 <b>{active_sum_calc}</b></div></div>",
        unsafe_allow_html=True,
    )
    if not df_stat.empty and "주차" in df_stat.columns:
        sc = df_stat.copy()
        sc["주차표시"] = sc["주차"].apply(format_week_display)
        sc["sd"] = sc["주차"].apply(get_date_from_week_str)
        sc = sc.sort_values(by="sd", ascending=False).drop(columns=["sd"]).rename(columns={"학생재적": "유년부 재적", "학생출석": "유년부 출석", "출석": "유년부 출석", "새친구추가예배": "추가", "총합계": "총합", "유년부합계": "유년부 합계", "추가입력(비고)": "비고", "내용(비고)": "행사명"})
        sc = sc.loc[:, ~sc.columns.duplicated()]
        for c in ["유년부 재적", "유년부 출석", "추가", "유년부 합계", "교사재적", "교사출석", "총합"]:
            if c in sc.columns:
                sc[c] = sc[c].apply(parse_int_safe).astype(int)
        pref = ["주차표시", "주차", "행사명", "유년부 재적", "유년부 출석", "추가", "유년부 합계", "교사재적", "교사출석", "총합", "비고", "업데이트일시"]
        disp = sc[[c for c in pref if c in sc.columns] + [c for c in sc.columns if c not in pref and c != "sheet_row"]]
        st.dataframe(disp.style.apply(lambda r: ["background-color:#ffebee; color:#d32f2f; font-weight:bold;"] * len(r) if parse_int_safe(r.get("유년부 출석", -1)) == 0 else ["background-color:#e3f2fd; color:#0366d6; font-weight:800;" if c in ("유년부 합계", "총합") else "" for c in r.index], axis=1), use_container_width=True, hide_index=True)
        st.download_button("📥 주차별 통계 CSV", data=disp.to_csv(index=False).encode("utf-8-sig"), file_name=f"{current_year}_주차별통계.csv", mime="text/csv", use_container_width=True)
    else:
        st.info("기록된 주차별 통계가 없습니다.")

    st.divider()
    st.markdown("##### 👤 개인별 누적 출석")
    rdf = df.copy() if st.checkbox("비활성 포함", value=False) else df[~df["is_inactive"]].copy()
    wcols = [c for c in rdf.columns if str(c).endswith("주") or re.match(r"^\d{4}-\d{2}-\d{2}$", str(c))]
    rdf["출석수"] = rdf[wcols].apply(lambda x: x.astype(str).str.strip().eq("1").sum(), axis=1) if wcols else 0
    stop = rdf[(rdf["role"] == "student") & (rdf["출석수"] > 0)]
    if not stop.empty:
        medals = ["🥇", "🥈", "🥉"]
        lines = [f"<div>{medals[i]} <b>{s}회</b> : {esc(', '.join(stop[stop['출석수'] == s]['이름'].tolist()))}</div>" for i, s in enumerate(sorted(stop["출석수"].unique(), reverse=True)[:3])]
        st.markdown(f"<div style='background:#f1f8ff; padding:10px 12px; border-radius:10px; margin-bottom:10px;'><div style='color:#0366d6; font-weight:800; margin-bottom:4px;'>🏆 학생 출석 TOP 3</div>{''.join(lines)}</div>", unsafe_allow_html=True)
    ctbl = rdf[[class_col, "이름", "구분", "출석수"]].sort_values(by=["출석수", "이름"], ascending=[False, True])
    st.dataframe(ctbl, use_container_width=True, hide_index=True)
    st.download_button("📥 개인별 누적 출석 CSV", data=ctbl.to_csv(index=False).encode("utf-8-sig"), file_name=f"{current_year}_누적출석.csv", mime="text/csv", use_container_width=True)

elif st.session_state["current_menu"] == "🧾 비용집행관리" and is_admin_user:
    st.markdown(f"#### 🧾 {current_year}년 비용집행관리")
    rc = pd.DataFrame()
    if not df_r.empty and "날짜" in df_r.columns:
        rc = df_r.copy()
        rc["ds"] = rc["날짜"].apply(parse_date_for_sort)
        rc["dt"] = pd.to_datetime(rc["날짜"], errors="coerce")
        rc["cn"] = rc["비용"].apply(parse_int_safe)
        rc = rc.sort_values(by=["ds", "sheet_row"]).reset_index(drop=True)
        ms = datetime.date.today().replace(day=1)
        st.markdown(f"<div class='summary-strip'><div class='summary-chip'>{ms.month}월 집행액 <b>{format_won(rc[rc['dt'].dt.date >= ms]['cn'].sum())}</b></div><div class='summary-chip highlight'>누적 집행액 <b>{format_won(rc['cn'].sum())}</b></div></div>", unsafe_allow_html=True)

    r_sub = render_sub_radio("rcpt_sub", ["👀 조회", "➕ 등록", "📝 수정", "🚨 삭제"])
    if r_sub == "👀 조회":
        if not rc.empty:
            sc1, sc2 = st.columns([2, 1.4], gap="small")
            sdir = sc1.radio("정렬", ["🔼 날짜순", "🔽 최신순"], horizontal=True, label_visibility="collapsed", key="rsort")
            if sc2.button("🔄 시트 날짜순 정리", use_container_width=True):
                try:
                    with st.spinner("정렬 중..."):
                        sync_sheet_sorted_by_date(ws_r, min_cols=7)
                    finish_and_return("✅ 날짜순 정렬 완료!", "rcpt_sub", "👀 조회")
                except Exception as err:
                    st.error(f"❌ 실패: {format_api_error(err)}")
            vd = rc["dt"].dropna()
            min_d, max_d = (vd.min().date(), vd.max().date()) if not vd.empty else (datetime.date.today(), datetime.date.today())
            f1, f2 = st.columns([1.3, 1.2], gap="small")
            dr = f1.date_input("조회 기간", value=(min_d, max_d), key=f"rdr_{current_year}")
            kw = f2.text_input("구매처/내용 검색", placeholder="검색어", key=f"rkw_{current_year}")
            sd, ed = (dr[0], dr[1]) if (isinstance(dr, (list, tuple)) and len(dr) == 2) else ((dr[0], dr[0]) if (isinstance(dr, (list, tuple)) and len(dr) == 1) else (min_d, max_d))
            fr = rc[rc["dt"].isna() | ((rc["dt"].dt.date >= sd) & (rc["dt"].dt.date <= ed))].copy()
            if kw.strip():
                k = kw.strip()
                fr = fr[fr["구매처"].astype(str).str.contains(k, case=False, na=False) | fr["내용"].astype(str).str.contains(k, case=False, na=False) | fr["비고"].astype(str).str.contains(k, case=False, na=False)]
            asc = sdir == "🔼 날짜순"
            ds = fr.sort_values(by=["ds", "sheet_row"], ascending=[asc, asc]).copy()
            if not ds.empty:
                ds["번호"], ds["비용표시"] = range(1, len(ds) + 1), ds["cn"].apply(format_won)
                disp = ds[["번호", "날짜", "구매처", "내용", "비용표시", "비고"]].rename(columns={"비용표시": "비용"})
                st.caption(f"조회 {len(ds)}건 / 합계: **{format_won(ds['cn'].sum())}**")
                st.dataframe(disp, use_container_width=True, hide_index=True)

                if "영수증사진" in ds.columns:
                    rimgs = ds[ds["영수증사진"].apply(lambda x: normalize_media_url(x).startswith("http"))]
                    if not rimgs.empty:
                        with st.expander(f"🖼️ 영수증 사진 보기 ({len(rimgs)}장)", expanded=False):
                            for _, rr in rimgs.iterrows():
                                ru = normalize_media_url(rr["영수증사진"])
                                st.markdown(f"**[{rr['번호']}] {safe_str(rr['날짜'])} · {safe_str(rr['구매처'])} ({format_won(rr['cn'])})**")
                                st.markdown(f"<a href='{ru}' target='_blank'><img src='{ru}' class='media-thumb' style='max-height:260px; margin-bottom:8px;'></a>", unsafe_allow_html=True)

                rep = fr.sort_values(by=["ds", "sheet_row"])
                h_r = (
                    f"<html><head><meta charset='utf-8'><title>비용집행내역</title><style>@page{{size:A4;margin:14mm 12mm;}}body{{font-family:'Malgun Gothic',sans-serif;max-width:210mm;margin:20px auto;}}h1,h2{{text-align:center;color:#0366d6;}}table{{width:100%;border-collapse:collapse;table-layout:fixed;}}th,td{{border:1px solid #ddd;padding:6px;font-size:12px;}}th{{background:#f1f8ff;}}.c{{text-align:center;}}.r{{text-align:right;white-space:nowrap;}}.rb{{page-break-inside:avoid;border:1px solid #e2e8f0;padding:10px;margin:14px 0;text-align:center;}}.rb img{{max-width:340px;max-height:420px;display:block;margin:8px auto;}}</style></head><body>"
                    f"<h1>{current_year}년 슈팅스타 유년부 비용집행내역</h1><p style='text-align:right;font-weight:bold;'>기간: {sd} ~ {ed} | 총합계: {int(rep['cn'].sum()):,}원</p>"
                    "<table><thead><tr><th style='width:7%;'>순번</th><th style='width:15%;'>날짜</th><th style='width:18%;'>구매처</th><th style='width:30%;'>내용</th><th style='width:14%;'>비용</th><th style='width:16%;'>비고</th></tr></thead><tbody>"
                    + "".join([f"<tr><td class='c'>{i}</td><td class='c'>{esc(rr['날짜'])}</td><td class='c'>{esc(rr['구매처'])}</td><td>{esc(rr['내용'])}</td><td class='r'>{int(rr['cn']):,}</td><td>{esc(rr['비고'])}</td></tr>" for i, (_, rr) in enumerate(rep.iterrows(), 1)])
                    + "</tbody></table><div style='page-break-before:always;'><h2>📸 영수증 사본</h2>"
                    + "".join([f"<div class='rb'><strong>[{i}] {esc(rr['날짜'])} {esc(rr['구매처'])} ({int(rr['cn']):,}원)</strong><img src='{normalize_media_url(rr['영수증사진'])}'></div>" for i, (_, rr) in enumerate(rep.iterrows(), 1) if normalize_media_url(rr.get("영수증사진", "")).startswith("http")])
                    + "</div></body></html>"
                )
                d1, d2 = st.columns(2, gap="small")
                d1.download_button("📥 엑셀(CSV)", data=disp.to_csv(index=False).encode("utf-8-sig"), file_name=f"{current_year}_비용집행.csv", mime="text/csv", use_container_width=True)
                d2.download_button("📄 인쇄/PDF (HTML)", data=h_r.encode("utf-8"), file_name=f"{current_year}_비용집행보고서.html", mime="text/html", use_container_width=True)
            else:
                st.warning("조건에 맞는 내역이 없습니다.")
        else:
            st.info("등록된 내역이 없습니다.")

    elif r_sub == "➕ 등록":
        rk = f"nr_{current_year}"
        sp = photo_picker_stable("📎 영수증 사진", "영수증 촬영", rk)
        with st.form(f"nrf_{current_year}"):
            rd = st.date_input("날짜", datetime.date.today()).strftime("%Y-%m-%d")
            rv = st.text_input("구매처")
            rt = st.text_input("내용")
            rco = st.number_input("비용 (원)", min_value=0, step=1000)
            rm = st.text_input("비고")
            if st.form_submit_button("💾 등록 완료 (날짜순 자동정렬)", type="primary", use_container_width=True):
                if not rv.strip() or rco == 0:
                    st.error("구매처와 비용을 입력해주세요.")
                else:
                    try:
                        with st.spinner("저장 중..."):
                            pu = upload_staged_media(sp, f"영수증_{rv}") if sp else ""
                            gs_retry(ws_r.append_row, [len(df_r) + 1 if not df_r.empty else 1, rd, rv.strip(), rt.strip(), format_won(rco), rm.strip(), pu])
                            sync_sheet_sorted_by_date(ws_r, min_cols=7)
                        finish_and_return(f"✅ '{rv.strip()}' 등록 완료!", "rcpt_sub", "👀 조회", reset_media_keys=rk)
                    except Exception as err:
                        st.error(f"❌ 실패: {format_api_error(err)}")

    elif r_sub == "📝 수정" and not rc.empty:
        opts = ["선택"] + rc.apply(lambda r: f"[{safe_str(r['날짜'])}] {safe_str(r['구매처'])} · {format_won(r['cn'])}", axis=1).tolist()
        si = st.selectbox("수정 대상 (날짜순)", range(len(opts)), format_func=lambda x: opts[x])
        if si > 0:
            t = rc.iloc[si - 1]
            ek = f"er_{t['sheet_row']}"
            sp = photo_picker_stable("📎 영수증 사진 변경", "영수증 재촬영", ek)
            with st.form(f"erf_{t['sheet_row']}"):
                ed = st.date_input("날짜", parse_date_safe(t["날짜"])).strftime("%Y-%m-%d")
                ev = st.text_input("구매처", value=safe_str(t["구매처"]))
                et = st.text_input("내용", value=safe_str(t["내용"]))
                ec = st.number_input("비용", value=int(t["cn"]), step=1000)
                em = st.text_input("비고", value=safe_str(t["비고"]))
                if st.form_submit_button("💾 수정 저장", type="primary", use_container_width=True):
                    try:
                        with st.spinner("저장 중..."):
                            pu = (upload_staged_media(sp, f"영수증_{ev}") or safe_str(t.get("영수증사진", ""))) if sp else safe_str(t.get("영수증사진", ""))
                            ri = int(t["sheet_row"])
                            chunked_update(ws_r, [gspread.Cell(ri, 2, ed), gspread.Cell(ri, 3, ev.strip()), gspread.Cell(ri, 4, et.strip()), gspread.Cell(ri, 5, format_won(ec)), gspread.Cell(ri, 6, em.strip()), gspread.Cell(ri, 7, pu)])
                            sync_sheet_sorted_by_date(ws_r, min_cols=7)
                        finish_and_return("✅ 수정 완료!", "rcpt_sub", "👀 조회", reset_media_keys=ek)
                    except Exception as err:
                        st.error(f"❌ 실패: {format_api_error(err)}")

    elif r_sub == "🚨 삭제" and not rc.empty:
        opts = ["선택"] + rc.apply(lambda r: f"[{safe_str(r['날짜'])}] {safe_str(r['구매처'])} · {format_won(r['cn'])}", axis=1).tolist()
        si = st.selectbox("삭제 대상 (날짜순)", range(len(opts)), format_func=lambda x: opts[x], key="del_r")
        if st.button("🚨 삭제 실행", type="primary", use_container_width=True) and si > 0:
            try:
                gs_retry(ws_r.delete_rows, int(rc.iloc[si - 1]["sheet_row"]))
                sync_sheet_sorted_by_date(ws_r, min_cols=7)
                finish_and_return("✅ 삭제 완료!", "rcpt_sub", "👀 조회")
            except Exception as err:
                st.error(f"❌ 실패: {format_api_error(err)}")

elif st.session_state["current_menu"] == "💰 교사 회비 사용내역" and is_admin_user:
    st.markdown(f"#### 💰 {current_year}년 교사 회비 장부")
    t_in = df_in["입금액"].apply(parse_int_safe).sum() if not df_in.empty and "입금액" in df_in.columns else 0
    t_out = df_out["지출액"].apply(parse_int_safe).sum() if not df_out.empty and "지출액" in df_out.columns else 0
    st.markdown(f"<div class='summary-strip'><div class='summary-chip'>🟢 수입 <b>{format_won(t_in)}</b></div><div class='summary-chip'>🔴 지출 <b>{format_won(t_out)}</b></div><div class='summary-chip highlight'>💲 잔액 <b>{format_won(t_in - t_out)}</b></div></div>", unsafe_allow_html=True)

    din = df_in.assign(ds=df_in["날짜"].apply(parse_date_for_sort)).sort_values(by=["ds", "sheet_row"]).reset_index(drop=True) if (not df_in.empty and "날짜" in df_in.columns) else pd.DataFrame()
    dout = df_out.assign(ds=df_out["날짜"].apply(parse_date_for_sort)).sort_values(by=["ds", "sheet_row"]).reset_index(drop=True) if (not df_out.empty and "날짜" in df_out.columns) else pd.DataFrame()

    l_sub = render_sub_radio("dues_sub", ["👀 전체 조회", "➕ 등록", "📝 수정", "🚨 삭제"])
    if l_sub == "👀 전체 조회":
        cl1, cl2 = st.columns(2, gap="small")
        with cl1:
            st.markdown("##### 📥 수입")
            if not din.empty:
                di = din[["날짜", "입금자명", "입금액", "비고"]].copy()
                di["입금액"] = di["입금액"].apply(format_won)
                st.dataframe(di, use_container_width=True, hide_index=True)
            else:
                st.info("수입 없음")
        with cl2:
            st.markdown("##### 📤 지출")
            if not dout.empty:
                do = dout[["날짜", "내용", "지출액", "비고"]].copy()
                do["지출액"] = do["지출액"].apply(format_won)
                st.dataframe(do, use_container_width=True, hide_index=True)
            else:
                st.info("지출 없음")

        if not dout.empty and "영수증사진" in dout.columns:
            oimgs = dout[dout["영수증사진"].apply(lambda x: normalize_media_url(x).startswith("http"))]
            if not oimgs.empty:
                with st.expander(f"🖼️ 회비 지출 영수증 ({len(oimgs)}장)", expanded=False):
                    for _, ro in oimgs.iterrows():
                        ou = normalize_media_url(ro["영수증사진"])
                        st.markdown(f"**{safe_str(ro['날짜'])} · {safe_str(ro['내용'])} ({format_won(ro['지출액'])})**")
                        st.markdown(f"<a href='{ou}' target='_blank'><img src='{ou}' class='media-thumb' style='max-height:240px;'></a>", unsafe_allow_html=True)

        hl = (
            f"<html><head><meta charset='utf-8'><title>교사회비 보고서</title><style>@page{{size:A4;margin:14mm 12mm;}}body{{font-family:'Malgun Gothic',sans-serif;max-width:210mm;margin:20px auto;}}h1,h2{{text-align:center;color:#0366d6;}}table{{width:100%;border-collapse:collapse;margin-bottom:18px;}}th,td{{border:1px solid #ddd;padding:6px;font-size:12px;}}th{{background:#f1f8ff;}}.c{{text-align:center;}}.r{{text-align:right;white-space:nowrap;}}.rb{{page-break-inside:avoid;border:1px solid #ddd;padding:10px;margin:12px 0;text-align:center;}}.rb img{{max-width:340px;max-height:420px;display:block;margin:8px auto;}}</style></head><body>"
            f"<h1>{current_year}년 교사 회비 사용내역</h1><p style='text-align:center;font-weight:bold;'>수입: {format_won(t_in)} | 지출: {format_won(t_out)} | 잔액: {format_won(t_in - t_out)}</p>"
            "<h2>📥 입금</h2><table><thead><tr><th>순번</th><th>날짜</th><th>입금자명</th><th>입금액</th><th>비고</th></tr></thead><tbody>"
            + ("".join([f"<tr><td class='c'>{i}</td><td class='c'>{esc(r['날짜'])}</td><td class='c'>{esc(r['입금자명'])}</td><td class='r'>{parse_int_safe(r['입금액']):,}</td><td>{esc(r['비고'])}</td></tr>" for i, (_, r) in enumerate(din.iterrows(), 1)]) if not din.empty else "<tr><td colspan='5' class='c'>없음</td></tr>")
            + "</tbody></table><h2>📤 지출</h2><table><thead><tr><th>순번</th><th>날짜</th><th>내용</th><th>지출액</th><th>비고</th></tr></thead><tbody>"
            + ("".join([f"<tr><td class='c'>{i}</td><td class='c'>{esc(r['날짜'])}</td><td>{esc(r['내용'])}</td><td class='r'>{parse_int_safe(r['지출액']):,}</td><td>{esc(r['비고'])}</td></tr>" for i, (_, r) in enumerate(dout.iterrows(), 1)]) if not dout.empty else "<tr><td colspan='5' class='c'>없음</td></tr>")
            + "</tbody></table><div style='page-break-before:always;'><h2>📸 영수증</h2>"
            + ("".join([f"<div class='rb'><strong>[{i}] {esc(r['날짜'])} {esc(r['내용'])} ({format_won(r['지출액'])})</strong><img src='{normalize_media_url(r['영수증사진'])}'></div>" for i, (_, r) in enumerate(dout.iterrows(), 1) if normalize_media_url(r.get("영수증사진", "")).startswith("http")]) if not dout.empty else "")
            + "</div></body></html>"
        )
        b1, b2 = st.columns(2, gap="small")
        b1.download_button("📄 회비장부 보고서 (HTML)", data=hl.encode("utf-8"), file_name=f"{current_year}_교사회비.html", mime="text/html", use_container_width=True)
        if b2.button("🔄 회비 시트 날짜순 정리", use_container_width=True):
            try:
                sync_sheet_sorted_by_date(ws_in, min_cols=5)
                sync_sheet_sorted_by_date(ws_out, min_cols=6)
                finish_and_return("✅ 날짜순 정렬 완료!", "dues_sub", "👀 전체 조회")
            except Exception as err:
                st.error(f"❌ 실패: {format_api_error(err)}")

    elif l_sub == "➕ 등록":
        rsub = render_sub_radio("dues_reg_sub", ["📥 입금 등록", "📤 지출 등록"])
        if rsub == "📥 입금 등록":
            with st.form(f"nin_{current_year}"):
                d = st.date_input("일자", datetime.date.today()).strftime("%Y-%m-%d")
                nm = st.text_input("입금자명")
                am = st.number_input("입금액 (원)", min_value=0, step=1000)
                mm = st.text_input("비고")
                if st.form_submit_button("💾 입금 등록", type="primary", use_container_width=True):
                    if nm.strip() and am > 0:
                        try:
                            gs_retry(ws_in.append_row, [len(df_in) + 1 if not df_in.empty else 1, d, nm.strip(), format_won(am), mm.strip()])
                            sync_sheet_sorted_by_date(ws_in, min_cols=5)
                            finish_and_return("✅ 입금 등록 완료!", "dues_sub", "👀 전체 조회")
                        except Exception as err:
                            st.error(f"❌ 실패: {format_api_error(err)}")
                    else:
                        st.error("입금자명과 금액을 입력해주세요.")
        else:
            ok = f"nout_{current_year}"
            sp = photo_picker_stable("📎 영수증 사진", "영수증 촬영", ok)
            with st.form(f"noutf_{current_year}"):
                d = st.date_input("일자", datetime.date.today()).strftime("%Y-%m-%d")
                ct = st.text_input("내용")
                am = st.number_input("지출액 (원)", min_value=0, step=1000)
                mm = st.text_input("비고")
                if st.form_submit_button("💾 지출 등록", type="primary", use_container_width=True):
                    if ct.strip() and am > 0:
                        try:
                            pu = upload_staged_media(sp, f"회비지출_{ct}") if sp else ""
                            gs_retry(ws_out.append_row, [len(df_out) + 1 if not df_out.empty else 1, d, ct.strip(), format_won(am), mm.strip(), pu])
                            sync_sheet_sorted_by_date(ws_out, min_cols=6)
                            finish_and_return("✅ 지출 등록 완료!", "dues_sub", "👀 전체 조회", reset_media_keys=ok)
                        except Exception as err:
                            st.error(f"❌ 실패: {format_api_error(err)}")
                    else:
                        st.error("내용과 금액을 입력해주세요.")

    elif l_sub == "📝 수정":
        et = st.radio("대상 장부", ["입금 장부", "지출 장부"], horizontal=True)
        if et == "입금 장부" and not din.empty:
            opts = ["선택"] + din.apply(lambda r: f"[{r['날짜']}] {r['입금자명']} · {format_won(r['입금액'])}", axis=1).tolist()
            si = st.selectbox("수정 내역", range(len(opts)), format_func=lambda x: opts[x])
            if si > 0:
                t = din.iloc[si - 1]
                with st.form(f"ein_{t['sheet_row']}"):
                    ed, en, ea, em = st.date_input("날짜", parse_date_safe(t["날짜"])).strftime("%Y-%m-%d"), st.text_input("입금자명", value=safe_str(t["입금자명"])), st.number_input("입금액", value=parse_int_safe(t["입금액"]), step=1000), st.text_input("비고", value=safe_str(t["비고"]))
                    if st.form_submit_button("💾 저장", type="primary", use_container_width=True):
                        try:
                            ri = int(t["sheet_row"])
                            chunked_update(ws_in, [gspread.Cell(ri, 2, ed), gspread.Cell(ri, 3, en.strip()), gspread.Cell(ri, 4, format_won(ea)), gspread.Cell(ri, 5, em.strip())])
                            sync_sheet_sorted_by_date(ws_in, min_cols=5)
                            finish_and_return("✅ 수정 완료!", "dues_sub", "👀 전체 조회")
                        except Exception as err:
                            st.error(f"❌ 실패: {format_api_error(err)}")
        elif et == "지출 장부" and not dout.empty:
            opts = ["선택"] + dout.apply(lambda r: f"[{r['날짜']}] {r['내용']} · {format_won(r['지출액'])}", axis=1).tolist()
            si = st.selectbox("수정 내역", range(len(opts)), format_func=lambda x: opts[x])
            if si > 0:
                t = dout.iloc[si - 1]
                ek = f"eout_{t['sheet_row']}"
                sp = photo_picker_stable("📎 영수증 변경", "영수증 재촬영", ek)
                with st.form(f"eoutf_{t['sheet_row']}"):
                    ed, ec, ea, em = st.date_input("날짜", parse_date_safe(t["날짜"])).strftime("%Y-%m-%d"), st.text_input("내용", value=safe_str(t["내용"])), st.number_input("지출액", value=parse_int_safe(t["지출액"]), step=1000), st.text_input("비고", value=safe_str(t["비고"]))
                    if st.form_submit_button("💾 저장", type="primary", use_container_width=True):
                        try:
                            pu = (upload_staged_media(sp, f"회비지출_{ec}") or safe_str(t.get("영수증사진", ""))) if sp else safe_str(t.get("영수증사진", ""))
                            ri = int(t["sheet_row"])
                            chunked_update(ws_out, [gspread.Cell(ri, 2, ed), gspread.Cell(ri, 3, ec.strip()), gspread.Cell(ri, 4, format_won(ea)), gspread.Cell(ri, 5, em.strip()), gspread.Cell(ri, 6, pu)])
                            sync_sheet_sorted_by_date(ws_out, min_cols=6)
                            finish_and_return("✅ 수정 완료!", "dues_sub", "👀 전체 조회", reset_media_keys=ek)
                        except Exception as err:
                            st.error(f"❌ 실패: {format_api_error(err)}")

    elif l_sub == "🚨 삭제":
        dt = st.radio("삭제 장부", ["입금 장부", "지출 장부"], horizontal=True)
        if dt == "입금 장부" and not din.empty:
            opts = ["선택"] + din.apply(lambda r: f"[{r['날짜']}] {r['입금자명']} · {format_won(r['입금액'])}", axis=1).tolist()
            si = st.selectbox("삭제 내역", range(len(opts)), format_func=lambda x: opts[x])
            if st.button("🚨 삭제", type="primary", use_container_width=True) and si > 0:
                try:
                    gs_retry(ws_in.delete_rows, int(din.iloc[si - 1]["sheet_row"]))
                    sync_sheet_sorted_by_date(ws_in, min_cols=5)
                    finish_and_return("✅ 삭제 완료!", "dues_sub", "👀 전체 조회")
                except Exception as err:
                    st.error(f"❌ 실패: {format_api_error(err)}")
        elif dt == "지출 장부" and not dout.empty:
            opts = ["선택"] + dout.apply(lambda r: f"[{r['날짜']}] {r['내용']} · {format_won(r['지출액'])}", axis=1).tolist()
            si = st.selectbox("삭제 내역", range(len(opts)), format_func=lambda x: opts[x])
            if st.button("🚨 삭제", type="primary", use_container_width=True) and si > 0:
                try:
                    gs_retry(ws_out.delete_rows, int(dout.iloc[si - 1]["sheet_row"]))
                    sync_sheet_sorted_by_date(ws_out, min_cols=6)
                    finish_and_return("✅ 삭제 완료!", "dues_sub", "👀 전체 조회")
                except Exception as err:
                    st.error(f"❌ 실패: {format_api_error(err)}")
