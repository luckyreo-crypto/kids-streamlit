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

INACTIVE_REASONS = ["이사", "졸업", "안나옴", "기타"]
INACTIVE_STATUS_ALL = set(INACTIVE_REASONS + ["비활성", "타교회"])

STUDENT_CLASS_TEMPLATES = [
    "1-1", "1-2", "1-3", "1-4",
    "2-1", "2-2", "2-3", "2-4",
    "3-1", "3-2", "3-3", "3-4",
    "1학년", "2학년", "3학년",
]
DEFAULT_CLASS_TEMPLATES = STUDENT_CLASS_TEMPLATES + ["선생님", "교역자"]

ROSTER_2027_HEADERS = [
    "학생ID", "학년(담임)", "이름", "사진", "생년월일", "구분", "담당반",
    "등록일", "변동일", "학교", "부모(아빠/엄마)", "연락처", "주소",
    "비고1", "비고2",
]

COMMON_MENUS = [
    "🏫 반", "✅ 출석", "📋 교적부 관리",
    "🌱 새친구", "🎂 생일", "🙏 기도순서",
    "📝 주보", "⚙️ 행사", "📊 통계",
]
FINANCE_MENU_LIST = ["🧾 비용집행관리", "💰 교사 회비 사용내역"]
FINANCE_MENUS = set(FINANCE_MENU_LIST)

MENU_SHORT_LABELS = {
    "🏫 반": "🏫 반",
    "✅ 출석": "✅ 출석",
    "📋 교적부 관리": "📋 교적부",
    "🌱 새친구": "🌱 새친구",
    "🎂 생일": "🎂 생일",
    "🙏 기도순서": "🙏 기도",
    "📝 주보": "📝 주보",
    "⚙️ 행사": "⚙️ 행사",
    "📊 통계": "📊 통계",
    "🧾 비용집행관리": "🧾 비용집행관리",
    "💰 교사 회비 사용내역": "💰 교사 회비장부",
}

DEFAULT_FONT_PX = 16.0


def calc_current_week_num(base_start_date: datetime.date) -> int:
    diff_days = (datetime.date.today() - base_start_date).days
    return max(1, min(52, (diff_days // 7) + 1))


# 저장 완료 후 조회 탭 이동 및 첨부파일 초기화 (위젯 생성 전 처리)
if "_pending_sub" in st.session_state:
    _sk, _sv = st.session_state.pop("_pending_sub")
    st.session_state[_sk] = _sv
    st.session_state[f"{_sk}_radio"] = _sv

if "_pending_media_reset" in st.session_state:
    _rkeys = st.session_state.pop("_pending_media_reset")
    for _rk in _rkeys:
        st.session_state.pop(f"_staged_{_rk}", None)
        st.session_state[f"_upver_{_rk}"] = st.session_state.get(f"_upver_{_rk}", 0) + 1
        st.session_state[f"_camtog_{_rk}"] = False

for _k, _dv in [
    ("selected_year", "2027"),
    ("base_font_size", DEFAULT_FONT_PX),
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
    """
    <script>
    try {
        const parentDoc = window.parent.document;
        let mv = parentDoc.querySelector('meta[name="viewport"]');
        if (!mv) { mv = parentDoc.createElement('meta'); mv.name = 'viewport'; parentDoc.head.appendChild(mv); }
        mv.content = 'width=device-width, initial-scale=1.0, maximum-scale=5.0, user-scalable=yes';
    } catch (e) {}
    </script>
    """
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
        min-height: 42px !important; border-radius: 10px !important; font-size: 0.95rem !important;
    }}
    button {{ min-height: 38px !important; border-radius: 10px !important; font-weight: 700 !important; }}

    /* 상단 구분형 메뉴바 */
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.top-nav-marker) {{
        background: linear-gradient(180deg, #eff6ff 0%, #f8fbff 100%) !important;
        border: 1.5px solid #bfdbfe !important; border-radius: 14px !important;
        padding: 8px 9px !important; margin-bottom: 10px !important; box-shadow: 0 2px 8px rgba(3, 102, 214, 0.06);
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.top-nav-marker) div[data-testid="stHorizontalBlock"] {{
        display: flex !important; flex-direction: row !important; flex-wrap: nowrap !important;
        gap: 5px !important; align-items: center !important; margin-bottom: 5px !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.top-nav-marker) div[data-testid="stHorizontalBlock"] > div[data-testid="column"],
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.top-nav-marker) div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"] {{
        flex: 1 1 0 !important; min-width: 0 !important; width: auto !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.top-nav-marker) button {{
        min-height: 36px !important; height: 36px !important; padding: 2px 4px !important; border-radius: 9px !important; line-height: 1.1 !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.top-nav-marker) button p {{
        font-size: 0.88rem !important; white-space: nowrap !important; letter-spacing: -0.3px !important; margin: 0 !important;
    }}
    .top-brand-bar {{ display: flex; align-items: center; justify-content: space-between; margin-bottom: 6px; gap: 6px; }}
    .top-brand-title {{ font-size: 1.04rem; font-weight: 800; color: #0b4ea2; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
    .role-pill {{ font-size: 0.74rem; font-weight: 800; padding: 2px 9px; border-radius: 999px; white-space: nowrap; }}
    .role-admin {{ background: #dbeafe; color: #1d4ed8; border: 1px solid #93c5fd; }}
    .role-user {{ background: #e2e8f0; color: #334155; border: 1px solid #cbd5e1; }}
    .nav-section-divider {{
        font-size: 0.75rem; font-weight: 800; color: #475569; border-top: 1px dashed #cbd5e1;
        margin: 6px 0 4px 0; padding-top: 5px; display: flex; align-items: center; gap: 4px;
    }}
    .nav-section-divider.admin-div {{ color: #1d4ed8; border-top-color: #93c5fd; }}

    /* 현황 요약 바 & 라디오 알약 */
    .summary-strip {{
        display: flex; flex-wrap: wrap; gap: 6px; background: #f8fafc; border: 1px solid #dce4ec;
        border-radius: 10px; padding: 7px 8px; margin-bottom: 10px; justify-content: space-between; align-items: center;
    }}
    .summary-chip {{
        flex: 1 1 auto; text-align: center; background: #ffffff; border: 1px solid #e2e8f0;
        border-radius: 8px; padding: 5px 6px; font-size: 0.84rem; line-height: 1.25; white-space: nowrap;
    }}
    .summary-chip b {{ color: #0366d6; font-size: 0.96rem; }}
    .summary-chip.highlight b {{ color: #d32f2f; }}
    div[role="radiogroup"] {{ display: flex !important; flex-wrap: wrap !important; gap: 6px !important; }}
    div[role="radiogroup"] > label {{
        background: #f1f5f9; border: 1px solid #cbd5e1; border-radius: 999px;
        padding: 4px 11px !important; margin: 0 !important; min-height: 34px; display: flex; align-items: center;
    }}
    .class-header {{
        background-color: #f1f8ff; padding: 8px 12px; border-radius: 8px; color: #0366d6;
        font-weight: 800; font-size: 1.04rem; margin: 4px 0 6px 0; border-left: 4px solid #0366d6;
    }}

    /* 개별 카드 (바깥 class-group-box 제외 -> 반응형 유지) */
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) {{
        padding: 6px 8px !important; border-radius: 12px !important; margin-bottom: 6px !important;
        border: 1px solid #dce4ec !important; background-color: #ffffff !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.homeroom-card):not(:has(.class-group-box)) {{
        background-color: #f0f7ff !important; border: 1.5px solid #93c5fd !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)):hover {{
        background-color: #f8fbff !important; border-color: #0366d6 !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) > div > div[data-testid="stVerticalBlock"] {{ gap: 0 !important; }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) div[data-testid="stHorizontalBlock"] {{
        display: flex !important; flex-direction: row !important; flex-wrap: nowrap !important; align-items: center !important; gap: 8px !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) div[data-testid="stHorizontalBlock"] > div[data-testid="column"]:nth-child(1),
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"]:nth-child(1) {{
        flex: 0 0 auto !important; min-width: 68px !important; width: auto !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) div[data-testid="stHorizontalBlock"] > div[data-testid="column"]:nth-child(2),
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"]:nth-child(2) {{
        flex: 1 1 auto !important; min-width: 0 !important; width: auto !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) div[data-testid="stHorizontalBlock"] > div[data-testid="column"]:nth-child(3),
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"]:nth-child(3) {{
        flex: 0 0 44px !important; min-width: 44px !important; width: 44px !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) div[data-testid="stButton"] {{
        width: 42px !important; display: flex !important; justify-content: center !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) button {{
        width: 42px !important; min-width: 42px !important; height: 42px !important; min-height: 42px !important;
        padding: 0 !important; display: flex !important; align-items: center !important; justify-content: center !important;
        overflow: visible !important; border-radius: 10px !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) button p {{
        margin: 0 !important; padding: 0 !important; font-size: 1.15rem !important; line-height: 1 !important; white-space: nowrap !important;
    }}

    /* 64x64 사각 프로필 사진 + 줄바꿈 없는 배지 */
    .member-photo-col {{ display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 4px; }}
    .simple-avatar {{
        width: 64px !important; height: 64px !important; min-width: 64px !important; min-height: 64px !important;
        border-radius: 10px !important; object-fit: cover !important; object-position: center 20% !important;
        display: block; flex-shrink: 0; border: 1px solid #e2e8f0; background-color: #f8fafc;
    }}
    .simple-avatar-icon {{
        width: 64px !important; height: 64px !important; min-width: 64px !important; min-height: 64px !important;
        border-radius: 10px !important; background-color: #eef6ff; border: 1px solid #dbeafe;
        display: flex; align-items: center; justify-content: center; font-size: 30px; flex-shrink: 0;
    }}
    .photo-under-badge {{
        display: inline-block; font-size: 0.74rem; font-weight: 800; color: #b91c1c;
        background-color: #fee2e2; border: 1px solid #fca5a5; border-radius: 5px;
        padding: 2px 6px; text-align: center; line-height: 1.2; white-space: nowrap !important;
        word-break: keep-all !important; width: max-content; min-width: 64px; box-sizing: border-box;
    }}
    .member-name-line {{
        display: flex; align-items: center; min-height: 64px; font-size: 1.06rem;
        line-height: 1.25; gap: 5px; flex-wrap: wrap; padding-left: 2px;
    }}
    .homeroom-badge {{
        font-size: 0.74rem; font-weight: 800; background: #0366d6; color: #ffffff;
        padding: 2px 7px; border-radius: 999px; white-space: nowrap;
    }}
    .staff-cls-badge {{
        font-size: 0.76rem; font-weight: 800; background: #dbeafe; color: #1d4ed8;
        border: 1px solid #93c5fd; padding: 1px 7px; border-radius: 999px; white-space: nowrap;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.attendance-card):not(:has(.class-group-box)) div[data-testid="stToggle"] {{
        padding: 0 !important; margin: 0 !important; min-height: 64px !important; display: flex; align-items: center;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.attendance-card):not(:has(.class-group-box)) div[data-testid="stToggle"] label p {{
        font-size: 1.02rem !important; font-weight: 800 !important; color: #111 !important;
    }}

    /* 행사 사진 균일 격자 & 첨부 확인 */
    .event-photo-grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 8px; width: 100%; margin-top: 8px; }}
    .event-photo-tile {{ display: block; width: 100%; aspect-ratio: 4 / 3; overflow: hidden; border-radius: 8px; border: 1px solid #e2e8f0; background: #f8fafc; }}
    .event-photo-tile img {{ width: 100%; height: 100%; object-fit: cover; display: block; }}
    .media-thumb {{ width: 100%; max-height: 260px; object-fit: contain; border-radius: 8px; background: #f8fafc; border: 1px solid #e2e8f0; }}
    .video-box {{ width: 100%; background: #000; border-radius: 10px; overflow: hidden; margin: 8px 0; }}
    .video-box iframe, .video-box video {{ width: 100%; height: 220px; max-height: 55vh; object-fit: contain; border: none; display: block; }}
    .staged-box {{ background: #ecfdf5; border: 1px solid #86efac; border-radius: 9px; padding: 6px 10px; font-size: 0.85rem; color: #166534; font-weight: 700; margin: 4px 0 8px 0; }}
    .fab-button {{
        position: fixed; bottom: 14px; right: 12px; width: 40px; height: 40px; display: flex; align-items: center; justify-content: center;
        background-color: rgba(3, 102, 214, 0.86); color: #ffffff !important; border-radius: 50%; text-decoration: none;
        font-weight: 800; font-size: 1.05rem; box-shadow: 0 3px 10px rgba(0, 0, 0, 0.22); z-index: 999999;
    }}

    @media (max-width: 768px) {{
        html {{ font-size: {max(13.0, font_px - 1.0):.1f}px !important; }}
        .block-container, div[data-testid="stAppViewBlockContainer"] {{ padding: 0.3rem 0.4rem 4.2rem 0.4rem !important; }}
        div[data-testid="stVerticalBlockBorderWrapper"]:has(.top-nav-marker) {{ padding: 6px 6px !important; }}
        div[data-testid="stVerticalBlockBorderWrapper"]:has(.top-nav-marker) div[data-testid="stHorizontalBlock"] {{ gap: 4px !important; margin-bottom: 4px !important; }}
        div[data-testid="stVerticalBlockBorderWrapper"]:has(.top-nav-marker) button {{ min-height: 35px !important; height: 35px !important; padding: 1px 2px !important; }}
        div[data-testid="stVerticalBlockBorderWrapper"]:has(.top-nav-marker) button p {{ font-size: 0.82rem !important; letter-spacing: -0.5px !important; }}
        .event-photo-grid {{ grid-template-columns: repeat(2, 1fr); gap: 6px; }}
        div[role="dialog"] > div {{ padding: 0.85rem !important; max-width: 96vw !important; }}
        h2, h3, h4 {{ margin-top: 0.2rem !important; margin-bottom: 0.4rem !important; }}
    }}
    .top-nav-marker, .class-group-box, .compact-member-card, .attendance-card, .homeroom-card {{ display: none; }}
    </style>
    """,
    unsafe_allow_html=True,
)

# ==========================================
# 2. 로그인 제어 (관리자 / 일반사용자 분리)
# ==========================================
admin_pwd = get_secret_safe("admin_password", "")
user_pwd = get_secret_safe("user_password", "")

if not st.session_state["authenticated"]:
    col1, col2, col3 = st.columns([1, 2, 1], gap="small")
    with col2:
        with st.container(border=True):
            st.markdown(f"<h2 style='text-align:center; color:#0366d6; margin-bottom:6px;'>🌱 {current_year} 슈팅스타 통합관리</h2>", unsafe_allow_html=True)
            st.markdown("<p style='text-align:center; color:#555; margin-bottom:6px;'>접속할 연도를 선택하세요</p>", unsafe_allow_html=True)
            render_year_switcher("login")
            st.markdown("<p style='text-align:center; color:gray; margin-top:12px;'>관리자 또는 일반사용자 비밀번호를 입력해주세요.</p>", unsafe_allow_html=True)
            pwd = st.text_input("비밀번호", type="password", placeholder="비밀번호 입력", label_visibility="collapsed")
            if st.button("🚀 접속하기", use_container_width=True, type="primary"):
                entered = pwd.strip()
                if admin_pwd and entered == admin_pwd:
                    st.session_state["authenticated"] = True
                    st.session_state["user_role_level"] = "admin"
                    st.rerun()
                elif user_pwd and entered == user_pwd:
                    st.session_state["authenticated"] = True
                    st.session_state["user_role_level"] = "user"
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
# 3. 유틸리티, API 재시도 보호막, 담임 매칭, 사진 첨부, A4 보고서
# ==========================================
def switch_menu_callback(menu_name, class_filter=None):
    if menu_name in FINANCE_MENUS and not is_admin_user:
        menu_name = "🏫 반"
    st.session_state["current_menu"] = menu_name
    if class_filter is not None:
        st.session_state["att_focus_class"] = class_filter


def safe_str(val):
    if pd.isna(val) or str(val).strip() in ["None", "nan", "NaT", ""]:
        return ""
    return str(val).strip()


def esc(val) -> str:
    return html.escape(safe_str(val))


def format_api_error(err: Exception) -> str:
    status = getattr(getattr(err, "response", None), "status_code", None)
    if status == 429:
        return "구글 시트 요청이 잠시 몰렸습니다(429). 10초 뒤 다시 눌러주세요."
    if status == 403:
        return "구글 시트 편집 권한이 없습니다(403). 시트 [공유]에서 서비스 계정 이메일을 '편집자'로 등록해 주세요."
    if status == 404:
        return "구글 시트를 찾을 수 없습니다(404). Secrets의 시트 ID를 확인해 주세요."
    if status == 400:
        return "구글 시트 범위/형식 오류(400)가 발생했습니다. [🔄 동기화] 후 다시 시도해 주세요."
    return f"구글 시트 통신 오류({status or type(err).__name__}). 잠시 후 다시 시도해 주세요."


def gs_retry(fn, *args, retries: int = 4, base_delay: float = 1.2, **kwargs):
    last_err = None
    for attempt in range(retries):
        try:
            return fn(*args, **kwargs)
        except gspread.exceptions.APIError as e:
            last_err = e
            status = getattr(getattr(e, "response", None), "status_code", None)
            if status in (429, 500, 502, 503, 504) and attempt < retries - 1:
                time.sleep(base_delay * (2 ** attempt))
                continue
            if status == 401 and attempt == 0:
                try:
                    init_connection.clear()
                    get_worksheets_for_sheet.clear()
                except Exception:
                    pass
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
            vals = gs_retry(ws_target.row_values, 1)
            cleaned = [str(h).strip() for h in vals]
            if cleaned:
                return cleaned
        except Exception:
            pass
    return [str(h).strip() for h in (fallback_headers or [])]


def ensure_sheet_cols(ws_target, min_col_count: int):
    if ws_target is None:
        return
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


def get_gubun_value(row) -> str:
    for col_name in ["구분", "학교상태", "상태"]:
        val = safe_str(row.get(col_name, ""))
        if val:
            return val
    return "학생"


def get_memo1(row) -> str:
    return safe_str(row.get("비고1", row.get("비고", "")))


def get_memo2(row) -> str:
    return safe_str(row.get("비고2", row.get("특이사항", "")))


def get_combined_memo(row) -> str:
    m1, m2 = get_memo1(row), get_memo2(row)
    if m1 and m2:
        return f"{m1} | [특이사항] {m2}"
    return f"[특이사항] {m2}" if m2 else m1


def parse_int_safe(val):
    if pd.isna(val) or str(val).strip() == "":
        return 0
    cleaned = re.sub(r"[^0-9.-]", "", str(val))
    if not cleaned or cleaned in ["-", ".", "-."]:
        return 0
    try:
        return int(float(cleaned))
    except Exception:
        return 0


def format_won(val):
    return f"{parse_int_safe(val):,}원"


def parse_date_safe(date_str):
    if not date_str or str(date_str).strip() == "":
        return datetime.date.today()
    try:
        clean_str = str(date_str).replace(" ", "").strip().rstrip(".").replace(".", "-").replace("/", "-")
        if len(clean_str) >= 10:
            clean_str = clean_str[:10]
        if len(clean_str) == 8 and clean_str.count("-") == 2:
            parts = clean_str.split("-")
            if len(parts[0]) == 2:
                clean_str = f"20{parts[0]}-{parts[1]}-{parts[2]}"
        if len(clean_str) == 8 and clean_str.count("-") == 0:
            return datetime.datetime.strptime(clean_str, "%Y%m%d").date()
        return datetime.datetime.strptime(clean_str, "%Y-%m-%d").date()
    except Exception:
        return datetime.date.today()


def parse_date_for_sort(date_str):
    s = safe_str(date_str)
    if not s:
        return datetime.date(9999, 12, 31)
    try:
        clean_str = s.replace(" ", "").rstrip(".").replace(".", "-").replace("/", "-")
        if len(clean_str) >= 10:
            clean_str = clean_str[:10]
        if len(clean_str) == 8 and clean_str.count("-") == 2:
            parts = clean_str.split("-")
            if len(parts[0]) == 2:
                clean_str = f"20{parts[0]}-{parts[1]}-{parts[2]}"
        if len(clean_str) == 8 and clean_str.count("-") == 0:
            return datetime.datetime.strptime(clean_str, "%Y%m%d").date()
        return datetime.datetime.strptime(clean_str, "%Y-%m-%d").date()
    except Exception:
        return datetime.date(9999, 12, 31)


def is_inactive_row(row) -> bool:
    g = get_gubun_value(row)
    return (g in INACTIVE_STATUS_ALL) or g.startswith("비활성")


def normalize_role_label(row) -> str:
    g = get_gubun_value(row)
    c = safe_str(row.get("학년(담임)", row.get("반", "")))
    if "목사" in g:
        return "목사님"
    if "전도사" in g:
        return "전도사님"
    if "교역자" in g:
        return "교역자"
    if g in ["선생님", "교사"]:
        return "선생님"
    if g in ["학생", "새친구", "일반"] or is_inactive_row(row):
        if any(k in c for k in ["목사님", "목사"]):
            return "목사님"
        if any(k in c for k in ["전도사님", "전도사"]):
            return "전도사님"
        if "교역자" in c:
            return "교역자"
        if any(k in c for k in ["선생님", "교사"]):
            return "선생님"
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
    if g in ["비활성", "타교회"]:
        return get_memo2(row) or get_memo1(row) or g
    return g


def is_new_friend_row(row) -> bool:
    return (get_gubun_value(row) == "새친구") or ("새친구" in get_combined_memo(row))


def get_role(row) -> str:
    role_lbl = normalize_role_label(row)
    if role_lbl in ["목사님", "교역자"]:
        return "pastor"
    if role_lbl in ["전도사님", "선생님", "교사"]:
        return "teacher"
    return "student"


def base_class_code(raw_cls: str) -> str:
    """'1-1 (홍길동 선생님)' -> '1-1' 추출"""
    s = safe_str(raw_cls)
    return s.split("(")[0].strip() if "(" in s else s


def is_staff_group_name(cls_name: str) -> bool:
    c = safe_str(cls_name).replace(" ", "")
    return any(k in c for k in ["선생님", "교사", "교역자", "목사", "전도사", "임원"])


def natural_sort_key(s):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"([0-9]+)", str(s).replace(" ", ""))]


def class_sort_key(c):
    c_str = str(c).replace(" ", "")
    priority = 1
    if any(k in c_str for k in ["교역자", "전도사", "목사"]):
        priority = 3
    elif any(k in c_str for k in ["선생님", "교사", "임원"]):
        priority = 2
    return (priority, natural_sort_key(c_str))


def extract_assigned_class(row, cls_col: str) -> str:
    """선생님/교역자의 담당반 추출 (1순위: 담당반 컬럼, 2순위: 학생반 소속, 3순위: 비고의 '1-1 담임')"""
    explicit = safe_str(row.get("담당반", ""))
    if explicit and explicit != "없음":
        return base_class_code(explicit)
    if row.get("role") not in ("teacher", "pastor"):
        return ""
    cur_c = safe_str(row.get(cls_col, ""))
    if cur_c and not is_staff_group_name(cur_c):
        return base_class_code(cur_c)
    memo = safe_str(row.get("combined_memo", "")).replace(" ", "")
    m1 = re.search(r"([1-6]-[1-9])\s*(?:담임|반)?", memo)
    if m1:
        return m1.group(1)
    m2 = re.search(r"([1-6]학년)\s*담임", memo)
    if m2:
        return m2.group(1)
    return ""


def parse_class_order_nums(cls_code: str) -> tuple:
    s = safe_str(cls_code).replace(" ", "")
    m = re.match(r"^(\d+)-(\d+)$", s)
    if m:
        return (int(m.group(1)), int(m.group(2)))
    m2 = re.match(r"^(\d+)학년$", s)
    if m2:
        return (int(m2.group(1)), 0)
    return (90, 90)


def get_teacher_sort_tuple(row) -> tuple:
    """목사 -> 전도사 -> 부장 -> 부감 -> 총무 -> 회계 -> 1-1~3-4 담임순 -> 기타"""
    nm = safe_str(row.get("이름", ""))
    if row.get("is_inactive"):
        return (9, 99, 99, 99, "", nm)
    role_lbl = safe_str(row.get("role_label", ""))
    text = f"{nm} {safe_str(row.get('combined_memo', ''))} {role_lbl}"
    asgn = safe_str(row.get("assigned_class", ""))
    m_num = re.search(r"\[(\d+)\]", text)
    if m_num:
        return (0, int(m_num.group(1)), 0, 0, asgn, nm)
    if "목사" in text:
        return (0, 5, 0, 0, asgn, nm)
    if "전도사" in text:
        return (0, 10, 0, 0, asgn, nm)
    if "부장" in text:
        return (1, 20, 0, 0, asgn, nm)
    if "부감" in text:
        return (1, 30, 0, 0, asgn, nm)
    if "총무" in text:
        return (1, 40, 0, 0, asgn, nm)
    if "회계" in text:
        return (1, 50, 0, 0, asgn, nm)
    if asgn:
        g_num, c_num = parse_class_order_nums(asgn)
        return (2, 60, g_num, c_num, asgn, nm)
    return (3, 70, 99, 99, "", nm)


def get_teachers_for_class(raw_class: str, df_all: pd.DataFrame, cls_col: str) -> list:
    """특정 학생 반을 담당하는 활성 선생님/교역자 목록 반환"""
    if df_all is None or df_all.empty or is_staff_group_name(raw_class):
        return []
    target_code = base_class_code(raw_class)
    if not target_code:
        return []
    staff_df = df_all[(df_all["role"].isin(["teacher", "pastor"])) & (~df_all["is_inactive"])].copy()
    if staff_df.empty:
        return []
    matched = staff_df[
        (staff_df["assigned_class"].astype(str).str.strip() == target_code)
        | (staff_df[cls_col].apply(base_class_code) == target_code)
    ].copy()
    if matched.empty:
        return []
    matched["_sort"] = matched.apply(get_teacher_sort_tuple, axis=1)
    matched = matched.sort_values(by="_sort")
    return [r.to_dict() for _, r in matched.iterrows()]


def get_class_display_title(raw_class: str, df_all: pd.DataFrame, cls_col: str) -> str:
    """학생 반 제목에 담임 표시 -> 예: '1-1 (홍길동 선생님)'"""
    c_str = safe_str(raw_class)
    if not c_str or is_staff_group_name(c_str):
        return c_str
    code = base_class_code(c_str)
    teachers = get_teachers_for_class(c_str, df_all, cls_col)
    if teachers:
        names = []
        for t in teachers:
            nm = safe_str(t.get("이름", ""))
            if nm:
                names.append(nm if any(k in nm for k in ["선생님", "교사", "목사", "전도사"]) else f"{nm} 선생님")
        if names:
            return f"{code} ({', '.join(names)})"
    return c_str


def is_enrolled_at_date(row, target_date):
    reg_str = safe_str(row.get("등록일", ""))
    if reg_str and parse_date_safe(reg_str) > target_date:
        return False
    if is_inactive_row(row):
        change_str = safe_str(row.get("변동일", ""))
        return parse_date_safe(change_str) > target_date if change_str else False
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
    """모바일 앨범 1회 선택 즉시 첨부 보장 (반드시 st.form 바깥에서 호출)"""
    ver = st.session_state.get(f"_upver_{key_prefix}", 0)
    stage_key = f"_staged_{key_prefix}"
    cam_tog_key = f"_camtog_{key_prefix}"

    uploaded = st.file_uploader(
        upload_label,
        type=None,
        accept_multiple_files=multiple,
        key=f"up_{key_prefix}_v{ver}",
        help="핸드폰 앨범의 사진(JPG/PNG/HEIC 등)을 선택하면 즉시 첨부됩니다.",
    )
    use_cam = st.toggle(f"📷 {camera_label}", value=False, key=cam_tog_key)
    cam_file = st.camera_input(camera_label, key=f"cam_{key_prefix}_v{ver}") if use_cam else None

    if multiple:
        staged_list = list(st.session_state.get(stage_key, []))
        existing_sigs = {(x["name"], len(x["data"])) for x in staged_list}
        incoming = list(uploaded) if uploaded else []
        if cam_file is not None:
            incoming.append(cam_file)
        for f_obj in incoming:
            try:
                raw_b = f_obj.getvalue()
                if not raw_b or len(raw_b) < 16:
                    continue
                fname = safe_str(getattr(f_obj, "name", "")) or f"photo_{len(staged_list) + 1}.jpg"
                ftype = safe_str(getattr(f_obj, "type", "")) or "image/jpeg"
                sig = (fname, len(raw_b))
                if sig not in existing_sigs and len(staged_list) < 15:
                    staged_list.append({"name": fname, "type": ftype, "data": raw_b})
                    existing_sigs.add(sig)
            except Exception:
                pass
        st.session_state[stage_key] = staged_list

        if staged_list:
            c_st1, c_st2 = st.columns([3.2, 1.0], gap="small")
            names_preview = ", ".join([x["name"] for x in staged_list[:3]]) + (
                f" 외 {len(staged_list) - 3}건" if len(staged_list) > 3 else ""
            )
            c_st1.markdown(f"<div class='staged-box'>✅ 첨부 완료 ({len(staged_list)}개): {esc(names_preview)}</div>", unsafe_allow_html=True)
            if c_st2.button("🗑️ 비우기", key=f"clr_{key_prefix}_v{ver}", use_container_width=True):
                st.session_state["_pending_media_reset"] = [key_prefix]
                st.rerun()
        return staged_list

    incoming_single = cam_file if cam_file is not None else uploaded
    if incoming_single is not None:
        try:
            raw_b = incoming_single.getvalue()
            if raw_b and len(raw_b) >= 16:
                st.session_state[stage_key] = {
                    "name": safe_str(getattr(incoming_single, "name", "")) or "photo.jpg",
                    "type": safe_str(getattr(incoming_single, "type", "")) or "image/jpeg",
                    "data": raw_b,
                }
        except Exception:
            pass

    staged_item = st.session_state.get(stage_key)
    if staged_item:
        kb = max(1, len(staged_item["data"]) // 1024)
        c_st1, c_st2 = st.columns([3.2, 1.0], gap="small")
        c_st1.markdown(f"<div class='staged-box'>✅ 첨부 완료: {esc(staged_item['name'])} ({kb:,}KB)</div>", unsafe_allow_html=True)
        if c_st2.button("🗑️ 취소", key=f"clr_{key_prefix}_v{ver}", use_container_width=True):
            st.session_state["_pending_media_reset"] = [key_prefix]
            st.rerun()
    return staged_item


def upload_staged_media(media_item, label_name: str) -> str:
    if not media_item or not isinstance(media_item, dict):
        return ""
    raw_bytes = media_item.get("data")
    if not raw_bytes or len(raw_bytes) < 16:
        return ""

    img, buf, file_data, b64, payload = None, None, raw_bytes, None, None
    try:
        orig_name = safe_str(media_item.get("name", "")) or "photo.jpg"
        orig_ext = "." + orig_name.split(".")[-1].strip().lower() if "." in orig_name else ".jpg"
        clean_name = re.sub(r"[^a-zA-Z0-9ㄱ-ㅣ가-힣_-]", "", str(label_name).strip()) or "첨부파일"
        final_filename = f"{clean_name}_{int(time.time())}_{str(uuid.uuid4())[:5]}{orig_ext}"
        safe_mime_type = safe_str(media_item.get("type", "")) or "image/jpeg"
        is_vid = safe_mime_type.startswith("video") or any(ext in orig_ext for ext in [".mp4", ".mov", ".m4v", ".webm"])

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
                file_data = buf.getvalue()
                safe_mime_type = "image/jpeg"
                final_filename = final_filename.rsplit(".", 1)[0] + ".jpg"
            except Exception:
                if not safe_mime_type.startswith("image"):
                    safe_mime_type = "image/jpeg"
            finally:
                for _o in (img, buf):
                    if _o is not None:
                        try:
                            _o.close()
                        except Exception:
                            pass
                img, buf = None, None

        b64 = base64.b64encode(file_data).decode("utf-8")
        file_data = None
        payload = {"fileName": final_filename, "mimeType": safe_mime_type, "base64Data": b64}
        b64 = None

        proxy_key = get_secret_safe("PROXY_AUTH_KEY", "")
        auth_header = {"Authorization": f"Bearer {proxy_key}"} if proxy_key else {}
        res_url, last_err = "", ""

        for attempt in range(3):
            try:
                headers_req = auth_header if (attempt == 0 and auth_header) else {}
                res = requests.post(GOOGLE_PROXY_URL, json=payload, headers=headers_req, timeout=120)
                if res.status_code == 200:
                    try:
                        url = safe_str(res.json().get("fileUrl", ""))
                        if url:
                            if is_vid and "vid=1" not in url:
                                url += "&vid=1" if "?" in url else "?vid=1"
                            st.toast(f"✅ '{orig_name}' 업로드 완료!", icon="🎉")
                            res_url = url
                            break
                        last_err = f"fileUrl 없음 ({res.text[:80]})"
                    except Exception:
                        last_err = f"응답 파싱 오류 ({res.text[:80]})"
                else:
                    last_err = f"HTTP {res.status_code}"
            except Exception as req_err:
                last_err = str(req_err)
            time.sleep(1.0)

        if not res_url:
            st.error(f"❌ '{orig_name}' 업로드 실패: {last_err}")
        return res_url
    except Exception as e:
        st.error(f"❌ 업로드 오류: {str(e)}")
        return ""
    finally:
        payload = None
        gc.collect()


def sync_sheet_sorted_by_date(ws_target, min_cols: int = 5, date_col_name: str = "날짜", num_col_name: str = "번호"):
    if ws_target is None:
        return
    all_vals = gs_retry(ws_target.get_all_values)
    if len(all_vals) <= 1:
        return

    header = [str(h).strip() for h in all_vals[0]]
    col_cnt = max(len(header), min_cols)
    date_idx = header.index(date_col_name) if date_col_name in header else 1
    num_idx = header.index(num_col_name) if num_col_name in header else -1

    data_rows = []
    for orig_i, row in enumerate(all_vals[1:]):
        padded = list(row) + [""] * max(0, col_cnt - len(row))
        if any(safe_str(cell) for cell in padded):
            data_rows.append((parse_date_for_sort(padded[date_idx]), orig_i, padded[:col_cnt]))
    data_rows.sort(key=lambda x: (x[0], x[1]))

    cells_to_write = []
    for new_i, (_, _, row_vals) in enumerate(data_rows, start=1):
        if num_idx >= 0:
            row_vals[num_idx] = str(new_i)
        sheet_r = new_i + 1
        for col_i, val in enumerate(row_vals, start=1):
            cells_to_write.append(gspread.Cell(sheet_r, col_i, str(val)))

    orig_data_len = len(all_vals) - 1
    if orig_data_len > len(data_rows):
        for clear_r in range(len(data_rows) + 2, orig_data_len + 2):
            for col_i in range(1, col_cnt + 1):
                cells_to_write.append(gspread.Cell(clear_r, col_i, ""))

    if cells_to_write:
        chunked_update(ws_target, cells_to_write)


def finish_and_return(msg: str, next_sub_key: str = None, next_sub_val: str = None, reset_media_keys=None):
    if next_sub_key and next_sub_val is not None:
        st.session_state["_pending_sub"] = (next_sub_key, next_sub_val)
    if reset_media_keys:
        st.session_state["_pending_media_reset"] = (
            [reset_media_keys] if isinstance(reset_media_keys, str) else list(reset_media_keys)
        )
    st.session_state["last_sync_time"] = datetime.datetime.now().strftime("%H:%M:%S")
    st.toast(msg, icon="✅")
    st.success(msg)
    fetch_sheet_values_by_id.clear()
    time.sleep(0.5)
    st.rerun()


def build_event_a4_html(rows_df: pd.DataFrame, doc_title: str, get_photo_fn, include_summary: bool = True) -> str:
    """A4(210mm) 고정 HTML 보고서: 1월→12월 순, 행사 1건당 1페이지"""
    parts = [
        "<!DOCTYPE html><html lang='ko'><head><meta charset='utf-8'>",
        f"<title>{esc(doc_title)}</title><style>",
        "@page { size: A4 portrait; margin: 12mm; } * { box-sizing: border-box; }",
        "body { font-family: 'Malgun Gothic','Apple SD Gothic Neo',sans-serif; color: #1e293b; margin: 0; padding: 16px 10px 40px 10px; background: #e2e8f0; }",
        ".toolbar { max-width: 210mm; margin: 0 auto 12px auto; display: flex; justify-content: space-between; align-items: center; gap: 8px; }",
        ".toolbar-hint { font-size: 12px; color: #334155; }",
        ".print-btn { background: #0366d6; color: #fff; border: none; padding: 9px 18px; border-radius: 7px; font-weight: 700; cursor: pointer; font-size: 13px; }",
        ".a4-page { width: 210mm; max-width: 100%; min-height: 280mm; margin: 0 auto 18px auto; padding: 14mm 13mm; background: #fff; border-radius: 6px; box-shadow: 0 4px 14px rgba(15,23,42,0.12); page-break-after: always; break-after: page; }",
        ".a4-page:last-child { page-break-after: auto; break-after: auto; margin-bottom: 0; }",
        "h1 { text-align: center; color: #0366d6; font-size: 19px; margin: 0 0 14px 0; padding-bottom: 8px; border-bottom: 2px solid #0366d6; }",
        "table.summary-tbl { width: 100%; border-collapse: collapse; table-layout: fixed; }",
        "table.summary-tbl th, table.summary-tbl td { border: 1px solid #cbd5e1; padding: 6px 7px; vertical-align: middle; line-height: 1.35; }",
        "table.summary-tbl th { background: #eff6ff; color: #1e3a8a; font-size: 12px; text-align: center; }",
        "td.col-no { width: 7%; text-align: center; font-size: 11px; color: #64748b; }",
        "td.col-date { width: 17%; text-align: center; white-space: nowrap; font-size: 11px; color: #334155; }",
        "td.col-title { width: 28%; font-size: 11.5px; font-weight: 700; word-break: keep-all; overflow-wrap: break-word; }",
        "td.col-desc { width: 48%; font-size: 11px; word-break: break-word; color: #334155; }",
        "tr { break-inside: avoid; page-break-inside: avoid; }",
        ".ev-header { display: flex; justify-content: space-between; align-items: baseline; gap: 10px; background: #f1f8ff; border-left: 5px solid #0366d6; padding: 9px 12px; border-radius: 6px; margin-bottom: 10px; }",
        ".ev-title { font-size: 16px; font-weight: 800; color: #0b4ea2; word-break: keep-all; }",
        ".ev-date { font-size: 12px; font-weight: 700; color: #475569; white-space: nowrap; }",
        ".ev-body { font-size: 12.5px; line-height: 1.55; margin: 0 2px 8px 2px; white-space: pre-wrap; word-break: break-word; }",
        ".ev-notice { font-size: 11.5px; color: #b91c1c; background: #fef2f2; border: 1px solid #fecaca; padding: 6px 9px; border-radius: 5px; margin-bottom: 10px; }",
        ".photo-grid { display: grid; gap: 8px; margin-top: 10px; width: 100%; }",
        ".photo-grid.cnt-1 { grid-template-columns: 1fr; max-width: 420px; margin-left: auto; margin-right: auto; }",
        ".photo-grid.cnt-2 { grid-template-columns: repeat(2, 1fr); }",
        ".photo-grid.cnt-3 { grid-template-columns: repeat(3, 1fr); }",
        ".photo-card { break-inside: avoid; page-break-inside: avoid; border: 1px solid #e2e8f0; border-radius: 6px; overflow: hidden; background: #f8fafc; display: flex; align-items: center; justify-content: center; padding: 2px; }",
        ".photo-grid.cnt-1 .photo-card { height: 270px; } .photo-grid.cnt-2 .photo-card { height: 185px; }",
        ".photo-grid.cnt-3 .photo-card { height: 145px; } .photo-grid.compact .photo-card { height: 115px; }",
        ".photo-card img { max-width: 100%; max-height: 100%; width: auto; height: auto; object-fit: contain; display: block; }",
        ".vid-note { font-size: 11px; color: #475569; margin-top: 10px; padding-top: 6px; border-top: 1px dashed #cbd5e1; }",
        "@media print { body { background: #fff; padding: 0; } .no-print { display: none !important; } .a4-page { width: auto; min-height: auto; margin: 0; padding: 0; box-shadow: none; border-radius: 0; } }",
        "</style></head><body>",
        "<div class='toolbar no-print'><span class='toolbar-hint'>💡 행사 1건당 A4 1페이지씩 구성되었습니다.</span>"
        "<button class='print-btn' onclick='window.print()'>🖨️ A4 인쇄 / PDF 저장</button></div>",
    ]

    if include_summary:
        parts.append(
            "<div class='a4-page'>"
            f"<h1>{esc(doc_title)}</h1>"
            "<table class='summary-tbl'><thead><tr><th style='width:7%;'>번호</th><th style='width:17%;'>날짜</th>"
            "<th style='width:28%;'>행사명</th><th style='width:48%;'>세부내용</th></tr></thead><tbody>"
        )
        for idx_s, (_, r_e) in enumerate(rows_df.iterrows(), start=1):
            desc_txt = safe_str(r_e.get("세부내용", ""))
            desc_short = desc_txt[:95] + ("..." if len(desc_txt) > 95 else "")
            parts.append(
                f"<tr><td class='col-no'>{idx_s}</td><td class='col-date'>{esc(r_e.get('날짜', ''))}</td>"
                f"<td class='col-title'>{esc(r_e.get('활동명', ''))}</td><td class='col-desc'>{esc(desc_short)}</td></tr>"
            )
        parts.append("</tbody></table></div>")

    total_ev = len(rows_df)
    for idx_ev, (_, r_e) in enumerate(rows_df.iterrows(), start=1):
        all_urls = [get_photo_fn(r_e, i) for i in range(1, 16) if get_photo_fn(r_e, i).startswith("http")]
        img_urls = [normalize_media_url(u) for u in all_urls if not is_video_url(u)]
        vid_urls = [normalize_media_url(u) for u in all_urls if is_video_url(u)]

        num_prefix = f"{idx_ev}. " if total_ev > 1 else ""
        parts.append(
            "<div class='a4-page'>"
            f"<div class='ev-header'><span class='ev-title'>{num_prefix}{esc(r_e.get('활동명', ''))}</span>"
            f"<span class='ev-date'>📅 {esc(r_e.get('날짜', ''))}</span></div>"
        )
        if safe_str(r_e.get("세부내용", "")):
            parts.append(f"<div class='ev-body'>{esc(r_e.get('세부내용', ''))}</div>")
        if safe_str(r_e.get("공지사항", "")):
            parts.append(f"<div class='ev-notice'><strong>📢 공지:</strong> {esc(r_e.get('공지사항', ''))}</div>")

        n_img = len(img_urls)
        if n_img > 0:
            g_cls = "photo-grid cnt-1" if n_img == 1 else ("photo-grid cnt-2" if n_img <= 4 else ("photo-grid cnt-3" if n_img <= 9 else "photo-grid cnt-3 compact"))
            parts.append(f"<div class='{g_cls}'>" + "".join([f"<div class='photo-card'><img src='{iu}' alt='행사 사진'></div>" for iu in img_urls]) + "</div>")
        if vid_urls:
            vid_links = " | ".join([f"<a href='{vu}' target='_blank'>동영상 {i}</a>" for i, vu in enumerate(vid_urls, 1)])
            parts.append(f"<div class='vid-note'>🎬 첨부 동영상: {vid_links}</div>")
        parts.append("</div>")

    parts.append("</body></html>")
    return "".join(parts)


# ==========================================
# 4. 구글 시트 연동 (일괄 1회 조회)
# ==========================================
@st.cache_resource
def init_connection():
    scopes = ["https://www.googleapis.com/auth/spreadsheets", "https://www.googleapis.com/auth/drive"]
    creds = Credentials.from_service_account_info(st.secrets["gcp_service_account"], scopes=scopes)
    return gspread.authorize(creds)


@st.cache_resource
def get_worksheets_for_sheet(sheet_id: str):
    client = init_connection()
    sh = gs_retry(client.open_by_key, sheet_id)
    existing_map = {ws_obj.title: ws_obj for ws_obj in gs_retry(sh.worksheets)}

    def safe_get_or_create(title, rows, cols, headers=None):
        if title in existing_map:
            return existing_map[title]
        ws_new = gs_retry(sh.add_worksheet, title, rows, cols)
        if headers:
            gs_retry(ws_new.append_row, headers)
        return ws_new

    ws_m = safe_get_or_create("교적부", 300, 70, ROSTER_2027_HEADERS)
    ws_a = safe_get_or_create("활동간식", 500, 20, ["날짜", "활동명", "세부내용", "공지사항"] + [f"사진{i}" for i in range(1, 16)] + ["등록일"])
    ws_s = safe_get_or_create("주차별통계", 200, 15, ["주차", "행사명", "유년부 재적", "유년부 출석", "추가", "유년부 합계", "교사재적", "교사출석", "총합", "비고", "업데이트일시"])
    ws_r = safe_get_or_create("영수증", 500, 10, ["번호", "날짜", "구매처", "내용", "비용", "비고", "영수증사진"])
    ws_in = safe_get_or_create("회비입금", 500, 10, ["번호", "날짜", "입금자명", "입금액", "비고"])
    ws_out = safe_get_or_create("회비지출", 500, 10, ["번호", "날짜", "내용", "지출액", "비고", "영수증사진"])
    ws_p = safe_get_or_create("기도순서", 500, 5, ["번호", "날짜", "이름", "비고"])
    ws_b = safe_get_or_create("주보관리", 60, 10, ["주차", "날짜", "주보이미지1", "주보이미지2", "비고", "업데이트일시"])
    return sh, ws_m, ws_a, ws_s, ws_r, ws_in, ws_out, ws_p, ws_b


@st.cache_data(ttl=180, max_entries=4)
def fetch_sheet_values_by_id(sheet_id: str):
    sh, *ws_list = get_worksheets_for_sheet(sheet_id)
    ranges = [f"'{ws_item.title}'" for ws_item in ws_list]
    try:
        resp = gs_retry(sh.values_batch_get, ranges)
        v_ranges = resp.get("valueRanges", [])
        if len(v_ranges) == len(ws_list):
            return [vr.get("values", []) for vr in v_ranges]
    except Exception:
        pass
    return [gs_retry(ws_item.get_all_values) for ws_item in ws_list]


@st.cache_data(ttl=600, max_entries=2)
def build_legacy_photo_lookup(current_sheet_id: str) -> dict:
    photo_map, seen_ids = {}, set()
    for sid in [YEAR_CONFIG["2026"]["sheet_id"], current_sheet_id]:
        if not sid or sid in seen_ids:
            continue
        seen_ids.add(sid)
        try:
            if sid == current_sheet_id:
                vals_all = fetch_sheet_values_by_id(sid)
                m_vals = vals_all[0] if vals_all else []
            else:
                sh_old = gs_retry(init_connection().open_by_key, sid)
                v_r = gs_retry(sh_old.values_batch_get, ["'교적부'"]).get("valueRanges", [])
                m_vals = v_r[0].get("values", []) if v_r else []
            if len(m_vals) < 2:
                continue
            h_row = [str(c).strip() for c in m_vals[0]]
            if "사진" not in h_row or "이름" not in h_row:
                continue
            p_idx, n_idx = h_row.index("사진"), h_row.index("이름")
            id_idx = h_row.index("학생ID") if "학생ID" in h_row else -1
            for r_vals in m_vals[1:]:
                if len(r_vals) <= max(p_idx, n_idx):
                    continue
                p_url, nm_raw = safe_str(r_vals[p_idx]), safe_str(r_vals[n_idx])
                if not p_url.startswith("http") or not nm_raw:
                    continue
                photo_map.setdefault(f"name:{clean_person_name_for_match(nm_raw)}", p_url)
                photo_map.setdefault(f"raw_name:{nm_raw}", p_url)
                if id_idx >= 0 and len(r_vals) > id_idx and safe_str(r_vals[id_idx]):
                    photo_map.setdefault(f"id:{safe_str(r_vals[id_idx])}", p_url)
        except Exception:
            continue
    return photo_map


def match_existing_photo(row, photo_lookup: dict) -> str:
    cur_p = safe_str(row.get("사진", ""))
    if cur_p.startswith("http"):
        return cur_p
    sid, nm = safe_str(row.get("학생ID", "")), safe_str(row.get("이름", ""))
    cnm = clean_person_name_for_match(nm)
    for key in [f"id:{sid}", f"name:{cnm}", f"raw_name:{nm}"]:
        if key and photo_lookup.get(key, "").startswith("http"):
            return photo_lookup[key]
    return ""


def force_refresh_data():
    st.cache_data.clear()
    st.session_state["last_sync_time"] = datetime.datetime.now().strftime("%H:%M:%S")
    st.rerun()


def ensure_roster_columns(ws_target, actual_headers: list, needed_cols: list) -> list:
    missing = [col for col in needed_cols if col not in actual_headers]
    if missing and ws_target is not None:
        start_c = len(actual_headers) + 1
        ensure_sheet_cols(ws_target, start_c + len(missing))
        h_cells = [gspread.Cell(1, start_c + i, mc) for i, mc in enumerate(missing)]
        actual_headers.extend(missing)
        chunked_update(ws_target, h_cells)
    return actual_headers


def append_member_record(
    ws_target, sheet_headers, name: str, class_name: str, gubun: str,
    assigned_class: str = "", birth_str: str = "", reg_date_str: str = "",
    school: str = "", memo1: str = "", memo2: str = "", staged_photo=None, is_inactive_flag: bool = False,
):
    clean_nm, clean_cls = safe_str(name), safe_str(class_name)
    clean_assigned = "" if safe_str(assigned_class) in ("", "없음") else base_class_code(assigned_class)
    p_url = upload_staged_media(staged_photo, clean_nm) if staged_photo else ""
    if not p_url:
        p_url = match_existing_photo({"이름": clean_nm}, build_legacy_photo_lookup(ACTIVE_SHEET_ID))

    actual_h = safe_get_headers(ws_target, sheet_headers) or list(ROSTER_2027_HEADERS)
    actual_h = ensure_roster_columns(ws_target, actual_h, ["구분", "담당반", "비고1", "비고2", "사진", "생년월일", "등록일", "변동일"])
    h_map = {str(h).strip(): idx for idx, h in enumerate(actual_h)}
    new_row = [""] * len(actual_h)
    today_str = datetime.date.today().strftime("%Y-%m-%d")

    field_vals = {
        "학생ID": f"S{current_year[2:]}-{str(uuid.uuid4())[:4].upper()}",
        "이름": clean_nm, "학년(담임)": clean_cls, "반": clean_cls,
        "생년월일": safe_str(birth_str), "구분": safe_str(gubun) or "학생", "학교상태": safe_str(gubun) or "학생",
        "담당반": clean_assigned, "등록일": safe_str(reg_date_str) or today_str,
        "변동일": today_str if is_inactive_flag else "", "학교": safe_str(school),
        "비고1": safe_str(memo1), "비고2": safe_str(memo2), "비고": safe_str(memo1), "사진": p_url,
    }
    for k, v in field_vals.items():
        if k in h_map:
            new_row[h_map[k]] = v
    gs_retry(ws_target.append_row, new_row)


def get_all_data(year_str: str):
    sheet_id = YEAR_CONFIG[year_str]["sheet_id"]
    try:
        _, *worksheets = get_worksheets_for_sheet(sheet_id)
        values_list = fetch_sheet_values_by_id(sheet_id)
        dfs = []
        for vals in values_list:
            clean_cols = [str(c).strip() for c in vals[0]] if len(vals) > 0 else []
            if len(vals) > 1 and len(clean_cols) > 0:
                max_len = len(clean_cols)
                norm_rows = [list(r)[:max_len] + [""] * max(0, max_len - len(r)) for r in vals[1:]]
                df_temp = pd.DataFrame(norm_rows, columns=clean_cols)
                df_temp["sheet_row"] = range(2, len(df_temp) + 2)
            else:
                df_temp = pd.DataFrame(columns=clean_cols)
            dfs.append(df_temp)
        df_m, df_a, df_s, df_r, df_in, df_out, df_p, df_b = dfs

        if not df_m.empty and "이름" in df_m.columns:
            df_m = df_m[df_m["이름"].astype(str).str.strip() != ""]
            df_m = df_m[~df_m["이름"].isin(["None", "nan", ""])]

        if not df_m.empty:
            if "구분" not in df_m.columns:
                df_m["구분"] = df_m["학교상태"] if "학교상태" in df_m.columns else (df_m["상태"] if "상태" in df_m.columns else "학생")
            df_m["구분"] = df_m.apply(get_gubun_value, axis=1)
            if "담당반" not in df_m.columns:
                df_m["담당반"] = ""
            if "비고1" not in df_m.columns:
                df_m["비고1"] = df_m["비고"] if "비고" in df_m.columns else ""
            if "비고2" not in df_m.columns:
                df_m["비고2"] = ""
            df_m["비고1"] = df_m.apply(get_memo1, axis=1)
            df_m["비고2"] = df_m.apply(get_memo2, axis=1)
            if "사진" not in df_m.columns:
                df_m["사진"] = ""
            photo_lookup = build_legacy_photo_lookup(sheet_id)
            df_m["사진"] = df_m.apply(lambda r: match_existing_photo(r, photo_lookup), axis=1)

        first_headers = [str(c).strip() for c in values_list[0][0]] if len(values_list[0]) > 0 else []
        return (
            worksheets[0], df_m, first_headers,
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
    role_badge_txt = "관리자 모드" if is_admin_user else "일반 사용자"
    role_cls = "role-admin" if is_admin_user else "role-user"
    st.markdown(
        f"<div class='top-brand-bar'><div class='top-brand-title'>🌱 {current_year} 슈팅스타 유년부</div>"
        f"<span class='role-pill {role_cls}'>{role_badge_txt}</span></div>",
        unsafe_allow_html=True,
    )

    cur_y = st.session_state["selected_year"]
    ctrl_cols = st.columns([1.0, 1.0, 1.25, 0.85, 0.85], gap="small")
    ctrl_cols[0].button("26년", key="top_y26", use_container_width=True, type="primary" if cur_y == "2026" else "secondary", on_click=select_year_callback, args=("2026",))
    ctrl_cols[1].button("27년", key="top_y27", use_container_width=True, type="primary" if cur_y == "2027" else "secondary", on_click=select_year_callback, args=("2027",))
    if ctrl_cols[2].button("🔄 동기화", help="구글 시트 변경사항 즉시 반영", use_container_width=True, key="top_sync"):
        force_refresh_data()
    if ctrl_cols[3].button("A-", help="글자 작게", use_container_width=True, key="top_f_minus"):
        st.session_state["base_font_size"] = max(13.0, round(float(st.session_state["base_font_size"]) - 1.0, 1))
        st.rerun()
    if ctrl_cols[4].button("A+", help="글자 크게", use_container_width=True, key="top_f_plus"):
        st.session_state["base_font_size"] = min(24.0, round(float(st.session_state["base_font_size"]) + 1.0, 1))
        st.rerun()

    st.markdown('<div class="nav-section-divider">📌 주요 메뉴</div>', unsafe_allow_html=True)
    for row_start in range(0, len(COMMON_MENUS), 3):
        row_items = COMMON_MENUS[row_start : row_start + 3]
        m_cols = st.columns(len(row_items), gap="small")
        for idx_c, m_name in enumerate(row_items):
            m_cols[idx_c].button(
                MENU_SHORT_LABELS.get(m_name, m_name),
                key=f"top_menu_{row_start + idx_c}",
                type="primary" if st.session_state["current_menu"] == m_name else "secondary",
                use_container_width=True,
                on_click=switch_menu_callback,
                args=(m_name,),
            )

    if is_admin_user:
        st.markdown('<div class="nav-section-divider admin-div">🔐 관리자 재정 관리</div>', unsafe_allow_html=True)
        fin_cols = st.columns(2, gap="small")
        for idx_f, f_name in enumerate(FINANCE_MENU_LIST):
            fin_cols[idx_f].button(
                MENU_SHORT_LABELS.get(f_name, f_name),
                key=f"top_fin_menu_{idx_f}",
                type="primary" if st.session_state["current_menu"] == f_name else "secondary",
                use_container_width=True,
                on_click=switch_menu_callback,
                args=(f_name,),
            )

if df is None or df.empty:
    st.warning(f"⚠️ {current_year}년 `교적부` 데이터가 비어 있거나 시트 공유 권한을 확인해야 합니다.")
    st.info(f"• 시트 주소: https://docs.google.com/spreadsheets/d/{ACTIVE_SHEET_ID}/edit\n• 공유 설정 확인 후 [🔄 동기화]를 눌러주세요.")
    if st.button("🔄 지금 다시 불러오기", type="primary"):
        force_refresh_data()
    st.stop()

class_col = "학년(담임)" if "학년(담임)" in df.columns else ("반" if "반" in df.columns else "")
if not class_col:
    df["학년(담임)"] = "미배정"
    class_col = "학년(담임)"

req_cols = ["학생ID", "학년(담임)", "이름", "생년월일", "구분", "담당반", "등록일", "변동일", "학교", "부모(아빠/엄마)", "연락처", "주소", "비고1", "비고2"]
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
df["assigned_class"] = df.apply(lambda r: extract_assigned_class(r, class_col), axis=1)

active_students = df[(df["role"] == "student") & (~df["is_inactive"])]
st_count = len(active_students[~active_students["is_new_friend"]])
new_count = len(active_students[active_students["is_new_friend"]])
active_staff = df[(df["role"].isin(["teacher", "pastor"])) & (~df["is_inactive"])]
tc_count = len(active_staff[active_staff["role"] == "teacher"])
ps_count = len(active_staff[active_staff["role"] == "pastor"])
total_inact = int(df["is_inactive"].sum())
active_sum_calc = len(df) - total_inact

weeks_list = [f"{i}주" for i in range(1, 53)]
custom_dates_list = [str(h) for h in headers if re.match(r"^\d{4}-\d{2}-\d{2}$", str(h))]
week_display_map = {f"{i}주": format_week_display(f"{i}주") for i in range(1, 53)}
for cd in custom_dates_list:
    week_display_map[cd] = f"📅 {cd} (수기입력)"
extended_weeks_list = weeks_list + sorted(custom_dates_list, reverse=True) + ["✏️ 직접 입력 (새 날짜)"]

# ==========================================
# 6. 인원 상세 / 수정 / 삭제 팝업
# ==========================================
@st.dialog("👤 인원 정보 상세 / 수정 / 삭제")
def edit_student_dialog(target_dict):
    tab_info, tab_edit, tab_del = st.tabs(["📄 정보", "✏️ 수정", "🗑️ 삭제"])
    with tab_info:
        col_i, col_f = st.columns([1, 2], gap="small")
        clean_p_url = normalize_media_url(target_dict.get("사진", ""))
        inact_txt = get_inactive_display_text(target_dict)
        if clean_p_url.startswith("http"):
            col_i.markdown(f'<img src="{clean_p_url}" class="media-thumb" style="width:100%;">', unsafe_allow_html=True)
        else:
            col_i.info("등록된 사진이 없습니다.")
        if inact_txt:
            col_i.error(f"비활성: {inact_txt}")

        c1, c2 = col_f.columns(2, gap="small")
        c1.markdown(f"**이름**: {safe_str(target_dict.get('이름', ''))}")
        c2.markdown(f"**소속**: {get_class_display_title(target_dict.get(class_col, ''), df, class_col)}")
        c1.markdown(f"**구분**: {get_gubun_value(target_dict)}")
        cur_asgn_disp = safe_str(target_dict.get("assigned_class", target_dict.get("담당반", "")))
        c2.markdown(f"**담당반**: {cur_asgn_disp or '-'}")
        c1.markdown(f"**생년월일**: {safe_str(target_dict.get('생년월일', ''))}")
        c2.markdown(f"**학교**: {safe_str(target_dict.get('학교', ''))}")
        c1.markdown(f"**연락처**: {safe_str(target_dict.get('연락처', ''))}")
        c2.markdown(f"**등록일**: {safe_str(target_dict.get('등록일', ''))}")
        st.markdown(f"**변동일**: {safe_str(target_dict.get('변동일', '')) or '-'}")
        st.markdown(f"**부모(아빠/엄마)**: {safe_str(target_dict.get('부모(아빠/엄마)', ''))}")
        st.markdown(f"**주소**: {safe_str(target_dict.get('주소', ''))}")
        st.markdown(f"**비고1**: {get_memo1(target_dict)}")
        st.markdown(f"**비고2 (특이사항)**: {get_memo2(target_dict)}")

    with tab_edit:
        cur_c = safe_str(target_dict.get(class_col, ""))
        sel_c_opts = base_class_choices + ["✏️ 직접 입력"]
        def_idx = sel_c_opts.index(cur_c) if cur_c in sel_c_opts else len(sel_c_opts) - 1

        cur_gubun = get_gubun_value(target_dict)
        is_already_inact = is_inactive_row(target_dict)
        cur_inact_reason = get_inactive_display_text(target_dict)
        gubun_choices = ["학생", "새친구", "선생님", "목사님", "전도사님", "비활성화 (직접입력)"]
        g_idx = 5 if is_already_inact else (gubun_choices.index(cur_gubun) if cur_gubun in gubun_choices else 0)

        cur_assigned = safe_str(target_dict.get("담당반", "")) or safe_str(target_dict.get("assigned_class", ""))
        if target_dict.get("role") == "student":
            cur_assigned = safe_str(target_dict.get("담당반", ""))
        assigned_opts = ["없음"] + student_class_choices + ["✏️ 직접 입력"]
        asgn_idx = 0 if not cur_assigned else (assigned_opts.index(cur_assigned) if cur_assigned in assigned_opts else len(assigned_opts) - 1)

        edit_photo_key = f"edit_m_{current_year}_{target_dict['sheet_row']}"
        staged_edit_photo = photo_picker_stable("📎 프로필 사진 변경 (앨범/파일)", "프로필 사진 촬영", edit_photo_key, multiple=False)

        with st.form(f"modal_edit_form_{target_dict['sheet_row']}"):
            e_name = st.text_input("이름", value=safe_str(target_dict.get("이름", "")))
            chosen_c = st.selectbox("소속 반/그룹 (선생님은 '선생님' 선택 권장)", sel_c_opts, index=def_idx)
            custom_c = st.text_input("소속 반/그룹 직접 입력", value=cur_c if chosen_c == "✏️ 직접 입력" else "")
            e_class = custom_c.strip() if chosen_c == "✏️ 직접 입력" else chosen_c

            chosen_g = st.selectbox("구분 / 비활성화", gubun_choices, index=g_idx)
            chosen_asgn = st.selectbox("🧑‍🏫 담당반 (선생님/교역자용 · 해당 반 제목 및 상단에 담임 표시)", assigned_opts, index=asgn_idx)
            custom_asgn = st.text_input("담당반 직접 입력", value=cur_assigned if chosen_asgn == "✏️ 직접 입력" else "", placeholder="예: 1-1")
            e_assigned = "" if chosen_asgn == "없음" else (custom_asgn.strip() if chosen_asgn == "✏️ 직접 입력" else chosen_asgn)

            inact_direct_input = st.text_input("비활성화 사유 직접 입력", value=cur_inact_reason if is_already_inact else "", placeholder="예: 이사, 졸업, 안나옴 등")

            bd_val = parse_date_safe(safe_str(target_dict.get("생년월일", "")))
            e_birth = st.date_input("생년월일", value=bd_val, min_value=datetime.date(1900, 1, 1)).strftime("%Y-%m-%d")
            e_reg = st.text_input("등록일 (YYYY-MM-DD)", value=safe_str(target_dict.get("등록일", "")))
            e_change = st.text_input("변동일 (YYYY-MM-DD)", value=safe_str(target_dict.get("변동일", "")))
            e_school = st.text_input("학교", value=safe_str(target_dict.get("학교", "")))
            e_phone = st.text_input("연락처", value=safe_str(target_dict.get("연락처", "")))
            e_parents = st.text_input("부모(아빠/엄마)", value=safe_str(target_dict.get("부모(아빠/엄마)", "")))
            e_addr = st.text_input("주소", value=safe_str(target_dict.get("주소", "")))
            e_memo1 = st.text_area("비고1 (직책 예: 부장, 부감, 총무, 회계)", value=get_memo1(target_dict))
            e_memo2 = st.text_area("비고2 (특이사항)", value=get_memo2(target_dict))

            if st.form_submit_button("💾 저장", type="primary", use_container_width=True):
                try:
                    with st.spinner("저장 중..."):
                        p_url = safe_str(target_dict.get("사진", ""))
                        if staged_edit_photo:
                            up_p = upload_staged_media(staged_edit_photo, e_name)
                            if up_p:
                                p_url = up_p

                        if chosen_g == "비활성화 (직접입력)" or inact_direct_input.strip():
                            reason_clean = inact_direct_input.strip() or "안나옴"
                            e_gubun = reason_clean if reason_clean in INACTIVE_REASONS else f"비활성: {reason_clean}"
                            if not e_change.strip():
                                e_change = datetime.date.today().strftime("%Y-%m-%d")
                        else:
                            e_gubun = chosen_g

                        r_idx = int(target_dict["sheet_row"])
                        actual_headers = ensure_roster_columns(ws, safe_get_headers(ws, headers), ["구분", "담당반", "비고1", "비고2", "사진"])
                        update_map = {
                            "이름": e_name.strip(), "학년(담임)": e_class, "반": e_class, "생년월일": e_birth,
                            "구분": e_gubun, "학교상태": e_gubun, "담당반": base_class_code(e_assigned) if e_assigned else "",
                            "등록일": e_reg.strip(), "변동일": e_change.strip(), "학교": e_school.strip(),
                            "부모(아빠/엄마)": e_parents.strip(), "연락처": e_phone.strip(), "주소": e_addr.strip(),
                            "비고1": e_memo1.strip(), "비고2": e_memo2.strip(), "비고": e_memo1.strip(), "사진": p_url,
                        }
                        cells_to_update = [gspread.Cell(r_idx, actual_headers.index(k) + 1, str(v)) for k, v in update_map.items() if k in actual_headers]
                        if cells_to_update:
                            chunked_update(ws, cells_to_update)
                    finish_and_return(f"✅ '{e_name}' 정보가 저장되었습니다.", reset_media_keys=edit_photo_key)
                except Exception as err:
                    st.error(f"❌ 저장 실패: {format_api_error(err)}")

    with tab_del:
        t_name = safe_str(target_dict.get("이름", ""))
        t_class = safe_str(target_dict.get(class_col, ""))
        st.warning(f"⚠️ '{t_name}' ({t_class}) 님을 교적부에서 영구 삭제합니다.")
        confirm_del = st.checkbox("위 인원을 교적부에서 삭제하는 것에 동의합니다.", key=f"chk_del_{target_dict['sheet_row']}")
        if st.button("🗑️ 인원 완전 삭제", type="primary", disabled=not confirm_del, use_container_width=True):
            try:
                with st.spinner("삭제 중..."):
                    gs_retry(ws.delete_rows, int(target_dict["sheet_row"]))
                finish_and_return(f"🗑️ '{t_name}' 님이 삭제되었습니다.")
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

    col_h1, col_h2 = st.columns([2.2, 1.2], gap="small")
    col_h1.markdown("#### 🏫 반별 명단 및 반편성")
    col_h2.button("✅ 출석체크", type="primary", use_container_width=True, on_click=switch_menu_callback, args=("✅ 출석", "전체보기"))

    existing_classes_sorted = sorted([str(c) for c in df[class_col].unique() if safe_str(c)], key=class_sort_key)
    class_display_map = {c: get_class_display_title(c, df, class_col) for c in existing_classes_sorted}

    fc1, fc2, fc3 = st.columns([2, 1.5, 1.3], gap="small")
    search_query = fc1.text_input("🔍 이름/비고 검색", placeholder="이름, 담당반, 학교, 비고 검색")
    sel_class_view = fc2.selectbox("반 선택", ["전체반"] + existing_classes_sorted, format_func=lambda x: "전체반" if x == "전체반" else class_display_map.get(x, x))
    show_inactive_class = fc3.toggle("비활성 인원 표시", value=False)

    with st.expander("🛠️ 반편성 / 담임 선생님 일괄 지정"):
        tab_hr, tab_assign, tab_rename = st.tabs(["🧑‍🏫 담임 일괄 지정", "👥 인원 반편성 이동", "✏️ 반 이름 일괄 수정"])

        with tab_hr:
            st.caption("선생님은 '선생님' 그룹에 모아두고, 아래에서 담당반만 선택하면 해당 반 제목과 맨 위에 담임이 자동 표시됩니다.")
            staff_for_hr = df[(df["role"].isin(["teacher", "pastor"])) & (~df["is_inactive"])].copy()
            if not staff_for_hr.empty:
                staff_for_hr["_sort"] = staff_for_hr.apply(get_teacher_sort_tuple, axis=1)
                staff_for_hr = staff_for_hr.sort_values(by="_sort")
                hr_opts = ["없음"] + student_class_choices
                with st.form(f"batch_hr_form_{current_year}"):
                    hr_selections = {}
                    for _, tr in staff_for_hr.iterrows():
                        r_id = int(tr["sheet_row"])
                        cur_a = safe_str(tr.get("assigned_class", ""))
                        a_idx = hr_opts.index(cur_a) if cur_a in hr_opts else 0
                        c_tl, c_ts = st.columns([1.4, 1.6], gap="small")
                        c_tl.markdown(f"<div style='padding-top:10px; font-weight:700;'>🧑‍🏫 {esc(tr['이름'])} <span style='font-size:0.8rem; color:#64748b;'>({esc(tr.get(class_col, ''))})</span></div>", unsafe_allow_html=True)
                        hr_selections[r_id] = c_ts.selectbox(f"{tr['이름']} 담당반", hr_opts, index=a_idx, label_visibility="collapsed", key=f"hr_sel_{current_year}_{r_id}")
                    if st.form_submit_button("💾 담임 배정 일괄 저장", type="primary", use_container_width=True):
                        try:
                            with st.spinner("담임 배정 저장 중..."):
                                actual_headers = ensure_roster_columns(ws, safe_get_headers(ws, headers), ["담당반"])
                                asgn_col_idx = actual_headers.index("담당반") + 1
                                cells_hr = [gspread.Cell(r_id, asgn_col_idx, "" if val == "없음" else val) for r_id, val in hr_selections.items()]
                                chunked_update(ws, cells_hr)
                            finish_and_return("✅ 담임 선생님 담당반 배정이 저장되었습니다!")
                        except Exception as err:
                            st.error(f"❌ 저장 실패: {format_api_error(err)}")
            else:
                st.info("등록된 활성 선생님/교역자가 없습니다.")

        with tab_assign:
            st.caption("대상 인원을 고른 뒤 배정할 반(예: 1-1, 선생님 등)을 한 번에 이동할 수 있습니다.")
            all_names_opts = df.apply(lambda r: f"[{safe_str(r.get(class_col, ''))}] {safe_str(r.get('이름', ''))} ({r['role_label']}) (행{r['sheet_row']})", axis=1).tolist()
            selected_targets = st.multiselect("대상 선택", all_names_opts)
            bc1, bc2 = st.columns(2, gap="small")
            target_class_choice = bc1.selectbox("배정 반/그룹 선택", base_class_choices + ["✏️ 직접 입력"])
            new_class_text = bc2.text_input("새 반/그룹 입력", placeholder="예: 1-1 또는 선생님")
            final_target_class = new_class_text.strip() if target_class_choice == "✏️ 직접 입력" else target_class_choice

            if st.button("📌 선택 인원 반편성 적용", type="primary", use_container_width=True):
                if not selected_targets or not final_target_class:
                    st.error("대상 인원과 배정할 반을 입력해주세요.")
                else:
                    try:
                        with st.spinner("반편성 반영 중..."):
                            actual_headers = safe_get_headers(ws, headers)
                            cells_upd = []
                            for label_str in selected_targets:
                                m_row = re.search(r"\(행(\d+)\)$", label_str)
                                if m_row:
                                    r_i = int(m_row.group(1))
                                    for c_k in ["학년(담임)", "반"]:
                                        if c_k in actual_headers:
                                            cells_upd.append(gspread.Cell(r_i, actual_headers.index(c_k) + 1, final_target_class))
                            if cells_upd:
                                chunked_update(ws, cells_upd)
                        finish_and_return(f"✅ {len(selected_targets)}명 → '{final_target_class}' 반편성 완료!")
                    except Exception as err:
                        st.error(f"❌ 반편성 오류: {format_api_error(err)}")

        with tab_rename:
            st.caption("특정 반 전체 인원의 '학년(담임)' 이름을 한 번에 수정합니다.")
            rn1, rn2 = st.columns(2, gap="small")
            src_cls = rn1.selectbox("변경할 기존 반", existing_classes_sorted, key="rename_src_cls")
            dst_cls = rn2.text_input("새 반 이름", value=src_cls, placeholder="예: 1-1", key="rename_dst_cls")
            if st.button("💾 반 이름 전체 반영", type="primary", use_container_width=True):
                if not dst_cls.strip():
                    st.error("새 반 이름을 입력해주세요.")
                else:
                    try:
                        with st.spinner("반 이름 일괄 수정 중..."):
                            target_rows = df[df[class_col] == src_cls]["sheet_row"].tolist()
                            actual_headers = safe_get_headers(ws, headers)
                            cells_rn = [gspread.Cell(int(r_i), actual_headers.index(c_k) + 1, dst_cls.strip()) for r_i in target_rows for c_k in ["학년(담임)", "반"] if c_k in actual_headers]
                            if cells_rn:
                                chunked_update(ws, cells_rn)
                        finish_and_return(f"✅ '{src_cls}' → '{dst_cls.strip()}' ({len(target_rows)}명) 변경 완료!")
                    except Exception as err:
                        st.error(f"❌ 반 이름 수정 오류: {format_api_error(err)}")

    all_classes = existing_classes_sorted if sel_class_view == "전체반" else [sel_class_view]
    for cls_idx, cls_name in enumerate(all_classes):
        cls_name_str = str(cls_name)
        is_staff_grp = is_staff_group_name(cls_name_str)
        cls_display_title = class_display_map.get(cls_name_str, cls_name_str)

        group = df[df[class_col] == cls_name_str].copy()
        if not show_inactive_class:
            group = group[~group["is_inactive"]]
        if search_query:
            q = search_query.strip()
            school_ser = group["학교"] if "학교" in group.columns else pd.Series([""] * len(group), index=group.index)
            group = group[
                group["이름"].astype(str).str.contains(q, case=False, na=False)
                | group["combined_memo"].astype(str).str.contains(q, case=False, na=False)
                | group["assigned_class"].astype(str).str.contains(q, case=False, na=False)
                | school_ser.astype(str).str.contains(q, case=False, na=False)
            ]
        if group.empty:
            continue

        if is_staff_grp:
            group["_sort_tuple"] = group.apply(get_teacher_sort_tuple, axis=1)
        else:
            def _st_sort(row):
                if row["is_inactive"]:
                    return (9, 99, 99, 99, "", safe_str(row["이름"]))
                if row["role"] in ["teacher", "pastor"]:
                    return get_teacher_sort_tuple(row)
                return (4 if row["is_new_friend"] else 5, 0, 0, 0, "", safe_str(row["이름"]))
            group["_sort_tuple"] = group.apply(_st_sort, axis=1)
        group = group.sort_values(by="_sort_tuple")

        active_in_group = len(group[~group["is_inactive"]])
        count_unit = f"활성 {active_in_group}명" if is_staff_grp else f"학생 {len(group[(~group['is_inactive']) & (group['role'] == 'student')])}명"

        # 1-B: 반 상단에 표시할 외부(선생님 그룹 소속) 담임 미니 프로필
        homeroom_teachers = []
        if not is_staff_grp and not search_query:
            in_group_rows = set(group["sheet_row"].astype(int).tolist())
            homeroom_teachers = [t for t in get_teachers_for_class(cls_name_str, df, class_col) if int(t["sheet_row"]) not in in_group_rows]

        with st.container(border=True):
            st.markdown('<div class="class-group-box"></div>', unsafe_allow_html=True)
            st.markdown(f"<div class='class-header'>{esc(cls_display_title)} <span style='font-size:0.86rem; font-weight:600;'>({count_unit})</span></div>", unsafe_allow_html=True)

            if homeroom_teachers:
                hr_cols = st.columns(min(3, max(1, len(homeroom_teachers))), gap="small")
                for h_i, t_dict in enumerate(homeroom_teachers):
                    tp_url = normalize_media_url(t_dict.get("사진", ""))
                    t_icon = "✝️" if t_dict.get("role") == "pastor" else "🧑‍🏫"
                    with hr_cols[h_i % len(hr_cols)]:
                        with st.container(border=True):
                            st.markdown('<div class="compact-member-card homeroom-card"></div>', unsafe_allow_html=True)
                            hc1, hc2, hc3 = st.columns([1.4, 3.2, 1.0], gap="small")
                            with hc1:
                                av_h = f'<img src="{tp_url}" loading="lazy" class="simple-avatar">' if tp_url.startswith("http") else f'<div class="simple-avatar-icon">{t_icon}</div>'
                                st.markdown(f"<div class='member-photo-col'>{av_h}</div>", unsafe_allow_html=True)
                            with hc2:
                                st.markdown(f"<div class='member-name-line'><b>{esc(t_dict['이름'])}</b><span class='homeroom-badge'>담임</span></div>", unsafe_allow_html=True)
                            with hc3:
                                if st.button("✏️", key=f"btn_hr_{current_year}_{cls_idx}_{t_dict['sheet_row']}", help="담임 정보 수정"):
                                    edit_student_dialog(t_dict)

            students_list = list(group.iterrows())
            for i in range(0, len(students_list), 3):
                cols = st.columns(3, gap="small")
                for j in range(3):
                    if i + j < len(students_list):
                        _, r = students_list[i + j]
                        inact_flag = r["is_inactive"]
                        inact_reason_disp = r["inactive_text"]
                        r_label = r["role_label"]
                        r_assigned = safe_str(r.get("assigned_class", ""))
                        icon = "🚫" if inact_flag else ("✝️" if r["role"] == "pastor" else "🧑‍🏫" if r["role"] == "teacher" else "🌱" if r["is_new_friend"] else "👤")
                        p_url = normalize_media_url(r.get("사진", ""))
                        name_html = f"<del style='color:#888; font-weight:700;'>{esc(r['이름'])}</del>" if inact_flag else f"<b>{esc(r['이름'])}</b>"

                        extra_tags = ""
                        if not inact_flag:
                            if is_staff_grp and r_assigned:
                                extra_tags += f"<span class='staff-cls-badge'>{esc(r_assigned)} 담임</span>"
                            elif r_label != "학생":
                                extra_tags += f"<span style='font-size:0.82rem; color:#0366d6;'>({esc(r_label)})</span>"
                        under_photo_html = f"<div class='photo-under-badge'>{esc(inact_reason_disp)}</div>" if inact_flag else ""

                        with cols[j]:
                            with st.container(border=True):
                                st.markdown('<div class="compact-member-card"></div>', unsafe_allow_html=True)
                                c_photo_col, c_name_col, c_act_col = st.columns([1.4, 3.2, 1.0], gap="small")
                                with c_photo_col:
                                    av_html = f'<img src="{p_url}" loading="lazy" class="simple-avatar">' if p_url.startswith("http") else f'<div class="simple-avatar-icon">{icon}</div>'
                                    st.markdown(f"<div class='member-photo-col'>{av_html}{under_photo_html}</div>", unsafe_allow_html=True)
                                with c_name_col:
                                    st.markdown(f"<div class='member-name-line'>{name_html}{extra_tags}</div>", unsafe_allow_html=True)
                                with c_act_col:
                                    if st.button("✏️", key=f"btn_dtl_{current_year}_{r['sheet_row']}", help="수정 및 상세"):
                                        edit_student_dialog(r.to_dict())

            if not is_staff_grp:
                with st.expander(f"➕ '{cls_display_title}' 새친구 빠른 추가"):
                    with st.form(f"qa_{current_year}_{cls_idx}_{cls_name_str.replace(' ', '_')}"):
                        col_n, col_b = st.columns([3, 2], gap="small")
                        new_n = col_n.text_input("이름", placeholder="새친구 이름 입력", label_visibility="collapsed")
                        new_bd = col_b.date_input("생일", value=datetime.date(2020, 1, 1), min_value=datetime.date(1950, 1, 1), label_visibility="collapsed").strftime("%Y-%m-%d")
                        if st.form_submit_button("등록", type="primary", use_container_width=True):
                            if not new_n.strip():
                                st.error("이름을 입력해주세요.")
                            else:
                                try:
                                    with st.spinner("등록 중..."):
                                        append_member_record(ws_target=ws, sheet_headers=headers, name=new_n, class_name=cls_name_str, gubun="새친구", birth_str=new_bd)
                                    finish_and_return(f"✅ '{new_n.strip()}' 님이 {cls_display_title} 새친구로 등록되었습니다.")
                                except Exception as err:
                                    st.error(f"❌ 등록 실패: {format_api_error(err)}")

elif st.session_state["current_menu"] == "✅ 출석":
    st.markdown(f"#### ✅ {current_year}년 주간 출석 체크")
    existing_classes_att = sorted([str(c) for c in df[class_col].unique() if safe_str(c)], key=class_sort_key)
    att_class_display_map = {c: get_class_display_title(c, df, class_col) for c in existing_classes_att}
    class_filter_att_opts = ["전체보기"] + existing_classes_att
    focus_c = st.session_state.get("att_focus_class", "전체보기")
    def_class_idx = class_filter_att_opts.index(focus_c) if focus_c in class_filter_att_opts else 0

    with st.container(border=True):
        c1, c2 = st.columns(2, gap="small")
        with c1:
            sel_w_raw = st.selectbox("출석 주차 / 기준일", extended_weeks_list, index=calc_current_week_num(start_date) - 1, format_func=lambda x: week_display_map.get(x, x))
            if sel_w_raw == "✏️ 직접 입력 (새 날짜)":
                target_date = st.date_input("새로운 날짜 선택", datetime.date.today())
                sel_w = target_date.strftime("%Y-%m-%d")
            else:
                sel_w = sel_w_raw
                target_date = get_date_from_week_str(sel_w)
        with c2:
            sel_class = st.selectbox("반 필터", class_filter_att_opts, index=def_class_idx, format_func=lambda x: "전체보기" if x == "전체보기" else att_class_display_map.get(x, x))
            st.session_state["att_focus_class"] = sel_class
            show_inactive = st.checkbox("👀 비활성 포함 전체명단 표시", value=False)

    att_df = df.copy() if show_inactive else df[df.apply(lambda r: is_enrolled_at_date(r, target_date), axis=1)].copy()
    if sel_class != "전체보기":
        att_df = att_df[att_df[class_col] == sel_class]
    if sel_w not in att_df.columns:
        att_df[sel_w] = ""

    ui_s_df = att_df[att_df["role"] == "student"]
    ui_t_df = att_df[att_df["role"].isin(["teacher", "pastor"])]
    s_p = len(ui_s_df[ui_s_df[sel_w].astype(str).str.strip() == "1"])
    t_p = len(ui_t_df[ui_t_df[sel_w].astype(str).str.strip() == "1"])

    saved_guest, saved_note, saved_event = 0, "", ""
    if not df_stat.empty and "주차" in df_stat.columns:
        match = df_stat[df_stat["주차"] == sel_w]
        if not match.empty:
            saved_guest = parse_int_safe(match.iloc[0].get("추가", match.iloc[0].get("새친구추가예배", 0)))
            saved_event = safe_str(match.iloc[0].get("행사명", ""))
            saved_note = safe_str(match.iloc[0].get("비고", match.iloc[0].get("내용(비고)", "")))

    st.markdown(
        f"<div class='summary-strip'>"
        f"<div class='summary-chip'>학생 <b>{s_p}</b>/{len(ui_s_df)}</div>"
        f"<div class='summary-chip'>교사 <b>{t_p}</b>/{len(ui_t_df)}</div>"
        f"<div class='summary-chip'>유년부합 <b>{s_p + saved_guest}</b></div>"
        f"<div class='summary-chip highlight'>총합 <b>{s_p + saved_guest + t_p}</b></div></div>",
        unsafe_allow_html=True,
    )

    with st.expander("🛠️ 추가 입력 (행사명 / 추가인원 / 비고)", expanded=bool(saved_event or saved_note or saved_guest)):
        c_e1, c_e2, c_e3 = st.columns([1, 2, 2], gap="small")
        guest_in = c_e1.number_input("🎉 추가 인원", min_value=0, value=saved_guest)
        event_text = c_e2.text_input("📢 행사명", value=saved_event, placeholder="예: 여름성경학교")
        custom_note = c_e3.text_input("📝 비고", value=saved_note)
        is_skip = st.toggle("⚠️ 예배 휴강(전체 결석 처리)")

    with st.form(f"att_toggle_form_{current_year}"):
        new_att = {}
        if not is_skip:
            grouped = att_df.groupby(class_col)
            for grp_class_name in sorted(grouped.groups.keys(), key=class_sort_key):
                grp_str = str(grp_class_name)
                is_staff_grp_att = is_staff_group_name(grp_str)
                grp_disp = att_class_display_map.get(grp_str, grp_str)
                st.markdown(f"<div class='class-header'>🏷️ {esc(grp_disp)}</div>", unsafe_allow_html=True)

                grp_df = grouped.get_group(grp_class_name).copy()
                if is_staff_grp_att:
                    grp_df["_sort"] = grp_df.apply(get_teacher_sort_tuple, axis=1)
                    grp_df = grp_df.sort_values(by="_sort")
                else:
                    grp_df = grp_df.sort_values(by=["이름"])

                students_list = list(grp_df.iterrows())
                for i in range(0, len(students_list), 3):
                    cols = st.columns(3, gap="small")
                    for j in range(3):
                        if i + j < len(students_list):
                            _, row = students_list[i + j]
                            inact_f = row["is_inactive"]
                            inact_reason_disp = row["inactive_text"]
                            icon = "🚫" if inact_f else ("✝️" if row["role"] == "pastor" else "🧑‍🏫" if row["role"] == "teacher" else "🌱" if row["is_new_friend"] else "👤")
                            p_url = normalize_media_url(row.get("사진", ""))
                            under_photo_html = f"<div class='photo-under-badge'>{esc(inact_reason_disp)}</div>" if inact_f else ""

                            tgl_label = safe_str(row["이름"])
                            r_asgn = safe_str(row.get("assigned_class", ""))
                            if is_staff_grp_att and r_asgn:
                                tgl_label = f"{tgl_label} ({r_asgn} 담임)"

                            with cols[j]:
                                with st.container(border=True):
                                    st.markdown('<div class="compact-member-card attendance-card"></div>', unsafe_allow_html=True)
                                    c_img_col, c_tgl_col = st.columns([1.4, 4.2], gap="small")
                                    with c_img_col:
                                        av_html = f'<img src="{p_url}" loading="lazy" class="simple-avatar">' if p_url.startswith("http") else f'<div class="simple-avatar-icon">{icon}</div>'
                                        st.markdown(f"<div class='member-photo-col'>{av_html}{under_photo_html}</div>", unsafe_allow_html=True)
                                    with c_tgl_col:
                                        is_on = str(row.get(sel_w, "")).strip() == "1"
                                        new_att[str(row["sheet_row"])] = st.toggle(tgl_label, value=is_on, key=f"tgl_{current_year}_{row['sheet_row']}_{sel_w}")

        if st.form_submit_button("💾 출석 저장 및 통계 반영", type="primary", use_container_width=True):
            try:
                with st.spinner("저장 중..."):
                    actual_h = safe_get_headers(ws, headers)
                    target_c = actual_h.index(sel_w) + 1 if sel_w in actual_h else len(actual_h) + 1
                    if sel_w not in actual_h:
                        ensure_sheet_cols(ws, target_c)
                        gs_retry(ws.update_cell, 1, target_c, sel_w)

                    if not is_skip:
                        cells_to_update = [gspread.Cell(int(r_str), target_c, "1" if v else "") for r_str, v in new_att.items()]
                        if cells_to_update:
                            chunked_update(ws, cells_to_update)

                    valid_df = df[df.apply(lambda r: is_enrolled_at_date(r, target_date), axis=1)].copy()
                    if sel_w not in valid_df.columns:
                        valid_df[sel_w] = ""
                    if is_skip:
                        save_s_p, save_t_p = 0, 0
                    else:
                        for r_str, v in new_att.items():
                            valid_df.loc[valid_df["sheet_row"] == int(r_str), sel_w] = "1" if v else ""
                        save_s_p = len(valid_df[(valid_df["role"] == "student") & (valid_df[sel_w].astype(str).str.strip() == "1")])
                        save_t_p = len(valid_df[(valid_df["role"].isin(["teacher", "pastor"])) & (valid_df[sel_w].astype(str).str.strip() == "1")])

                    student_count = len(valid_df[valid_df["role"] == "student"])
                    teacher_count = len(valid_df[valid_df["role"].isin(["teacher", "pastor"])])

                    stat_headers = safe_get_headers(ws_stat, list(df_stat.columns) if not df_stat.empty else [])
                    norm = lambda t: re.sub(r"\s+", "", str(t))
                    h_map = {norm(h): idx for idx, h in enumerate(stat_headers)}

                    req_h = ["주차", "행사명", "유년부 재적", "유년부 출석", "추가", "유년부 합계", "교사재적", "교사출석", "총합", "비고", "업데이트일시"]
                    missing = [h for h in req_h if norm(h) not in h_map]
                    if missing:
                        start_col = len(stat_headers) + 1
                        ensure_sheet_cols(ws_stat, start_col + len(missing))
                        h_cells = [gspread.Cell(1, start_col + i, mh) for i, mh in enumerate(missing)]
                        for mh in missing:
                            stat_headers.append(mh)
                            h_map[norm(mh)] = len(stat_headers) - 1
                        chunked_update(ws_stat, h_cells)

                    new_row = [""] * len(stat_headers)
                    val_map = {
                        norm("주차"): sel_w, norm("행사명"): event_text, norm("유년부 재적"): student_count,
                        norm("유년부 출석"): save_s_p, norm("추가"): guest_in, norm("유년부 합계"): save_s_p + guest_in,
                        norm("교사재적"): teacher_count, norm("교사출석"): save_t_p, norm("총합"): save_s_p + guest_in + save_t_p,
                        norm("비고"): custom_note, norm("업데이트일시"): str(datetime.datetime.now()),
                    }
                    for k, v in val_map.items():
                        if k in h_map:
                            new_row[h_map[k]] = v

                    match_stat = df_stat[df_stat["주차"] == sel_w] if not df_stat.empty and "주차" in df_stat.columns else pd.DataFrame()
                    if not match_stat.empty:
                        row_idx = int(match_stat.iloc[0]["sheet_row"])
                        chunked_update(ws_stat, [gspread.Cell(row_idx, c_i + 1, str(val)) for c_i, val in enumerate(new_row)])
                    else:
                        gs_retry(ws_stat.append_row, [str(v) for v in new_row])
                finish_and_return(f"✅ {sel_w} 출석 및 통계가 저장되었습니다.")
            except Exception as err:
                st.error(f"❌ 출석 저장 실패: {format_api_error(err)}")

elif st.session_state["current_menu"] == "📋 교적부 관리":
    st.markdown(f"#### 📋 {current_year}년 교적부 관리")
    m_sub = render_sub_radio("m_sub", ["👀 전체보기", "➕ 인원추가"])

    if m_sub == "👀 전체보기":
        matched_cnt = int((df["사진"].apply(lambda x: safe_str(x).startswith("http"))).sum()) if "사진" in df.columns else 0
        with st.expander(f"🖼️ 기존 사진 연결 현황 ({matched_cnt}/{len(df)}명 연결됨)", expanded=False):
            if st.button("💾 연결된 사진 URL 시트에 반영", use_container_width=True, type="primary"):
                try:
                    with st.spinner("연결된 사진 URL 저장 중..."):
                        actual_h = ensure_roster_columns(ws, safe_get_headers(ws, headers), ["사진"])
                        p_col_idx = actual_h.index("사진") + 1
                        cells_p = [gspread.Cell(int(r_item["sheet_row"]), p_col_idx, safe_str(r_item.get("사진", ""))) for _, r_item in df.iterrows() if safe_str(r_item.get("사진", "")).startswith("http")]
                        chunked_update(ws, cells_p)
                    finish_and_return(f"✅ {len(cells_p)}명의 사진 URL을 시트에 반영했습니다.")
                except Exception as err:
                    st.error(f"❌ 반영 실패: {format_api_error(err)}")
        st.dataframe(df[available_cols], use_container_width=True, hide_index=True)

    elif m_sub == "➕ 인원추가":
        st.markdown("##### ✨ 새 인원 / 선생님 등록")
        add_m_photo_key = f"add_m_{current_year}"
        staged_add_photo = photo_picker_stable("📎 사진 선택 (앨범/파일)", "인원 사진 촬영", add_m_photo_key, multiple=False)

        with st.form(f"add_new_{current_year}"):
            col1, col2 = st.columns(2, gap="small")
            n_name = col1.text_input("이름 (필수)", placeholder="예: 홍길동 / 김선생님")
            n_gubun_sel = col2.selectbox("구분 선택", ["학생", "새친구", "선생님", "목사님", "전도사님", "비활성화 (직접입력)"], index=0)
            n_class_sel = col1.selectbox("소속 반/그룹 선택 (선생님은 '선생님' 권장)", base_class_choices + ["✏️ 직접 입력"])
            n_class_custom = col2.text_input("소속 반/그룹 직접 입력", placeholder="위에서 '직접 입력' 선택 시")
            n_class = n_class_custom.strip() if n_class_sel == "✏️ 직접 입력" else n_class_sel

            n_assigned_sel = col1.selectbox("🧑‍🏫 담당반 (선생님/교역자용)", ["없음"] + student_class_choices)
            n_school = col2.text_input("학교/소속")

            n_birth = col1.date_input("생년월일", value=datetime.date(2019, 1, 1), min_value=datetime.date(1940, 1, 1), max_value=datetime.date.today()).strftime("%Y-%m-%d")
            n_reg = col2.date_input("등록일자", value=datetime.date.today()).strftime("%Y-%m-%d")
            n_inact_direct = st.text_input("비활성화 사유 직접 입력 (비활성화 시에만 입력)", placeholder="예: 이사, 졸업, 안나옴")
            n_memo1 = st.text_input("비고1 (직책 예: 부장, 부감, 총무, 회계)")
            n_memo2 = st.text_area("비고2 (특이사항)")

            if st.form_submit_button("✨ 등록하기", type="primary", use_container_width=True):
                if not n_name.strip() or not n_class:
                    st.error("이름과 소속 반/그룹을 입력해주세요.")
                else:
                    try:
                        with st.spinner("등록 중..."):
                            is_inact_new = (n_gubun_sel == "비활성화 (직접입력)") or bool(n_inact_direct.strip())
                            r_txt = n_inact_direct.strip() or "안나옴"
                            final_g = (r_txt if r_txt in INACTIVE_REASONS else f"비활성: {r_txt}") if is_inact_new else n_gubun_sel
                            append_member_record(
                                ws_target=ws, sheet_headers=headers, name=n_name, class_name=n_class, gubun=final_g,
                                assigned_class="" if n_assigned_sel == "없음" else n_assigned_sel,
                                birth_str=n_birth, reg_date_str=n_reg, school=n_school, memo1=n_memo1, memo2=n_memo2,
                                staged_photo=staged_add_photo, is_inactive_flag=is_inact_new,
                            )
                        finish_and_return(f"✅ '{n_name.strip()}' ({final_g}) 등록 완료!", "m_sub", "👀 전체보기", reset_media_keys=add_m_photo_key)
                    except Exception as err:
                        st.error(f"❌ 등록 실패: {format_api_error(err)}")

elif st.session_state["current_menu"] == "🌱 새친구":
    st.markdown(f"#### 🌱 {current_year}년 새친구 명단")
    news = df[df["is_new_friend"] & (~df["is_inactive"])].copy()
    if not news.empty:
        st.dataframe(news[available_cols], use_container_width=True, hide_index=True)
    else:
        st.info("등록된 새친구가 없습니다.")

elif st.session_state["current_menu"] == "🎂 생일":
    st.markdown(f"#### 🎂 {current_year}년 월별 생일 명단")
    b_map = {i: [] for i in range(1, 13)}
    for _, r in df[~df["is_inactive"]].iterrows():
        b = safe_str(r.get("생년월일", "")).replace(".", "-").replace("/", "-")
        if "-" in b and len(b.split("-")) == 3:
            try:
                m, d = int(b.split("-")[1]), int(b.split("-")[2])
                if 1 <= m <= 12 and 1 <= d <= 31:
                    cls_tag = f"{r['assigned_class']} 담임" if (r["role"] in ["teacher", "pastor"] and safe_str(r.get("assigned_class", ""))) else base_class_code(r.get(class_col, ""))
                    b_map[m].append({"name": r["이름"], "class": cls_tag, "day": d, "role": r["role"]})
            except Exception:
                pass
    curr_month = datetime.date.today().month
    for row_idx in range(4):
        cols = st.columns(3, gap="small")
        for col_idx in range(3):
            m = row_idx * 3 + col_idx + 1
            with cols[col_idx]:
                with st.container(border=True):
                    badge = " <span style='font-size:0.75rem; background:#dbeafe; color:#1d4ed8; padding:2px 6px; border-radius:999px;'>이번 달</span>" if m == curr_month else ""
                    st.markdown(f"<h5 style='color:#0366d6; margin:0 0 6px 0;'>📅 {m}월{badge}</h5>", unsafe_allow_html=True)
                    if b_map[m]:
                        for p in sorted(b_map[m], key=lambda x: x["day"]):
                            n_disp = (
                                f"<span style='color:#2E7D32;'>✝️ <b>{esc(p['name'])}</b></span>" if p["role"] == "pastor"
                                else f"<span style='color:#E91E63;'>🧑‍🏫 <b>{esc(p['name'])}</b></span>" if p["role"] == "teacher"
                                else f"<span>🎈 <b>{esc(p['name'])}</b></span>"
                            )
                            st.markdown(
                                f"<div style='display:flex; justify-content:space-between; margin-bottom:4px; border-bottom:1px dashed #eef2f6; padding-bottom:2px;'>"
                                f"<span>{n_disp} <span style='font-size:0.82rem; color:gray;'>({esc(p['class'])})</span></span>"
                                f"<strong style='color:#e65100;'>{p['day']}일</strong></div>",
                                unsafe_allow_html=True,
                            )
                    else:
                        st.markdown("<div style='text-align:center; color:#bbb; padding:6px 0;'>생일자 없음</div>", unsafe_allow_html=True)

elif st.session_state["current_menu"] == "🙏 기도순서":
    st.markdown(f"#### 🙏 {current_year}년 예배 기도순서")
    df_p_calc = pd.DataFrame()
    if not df_p.empty and "날짜" in df_p.columns:
        df_p_calc = df_p.copy()
        df_p_calc["날짜_sort"] = df_p_calc["날짜"].apply(parse_date_for_sort)
        df_p_calc["날짜_dt"] = pd.to_datetime(df_p_calc["날짜"], errors="coerce")
        df_p_calc = df_p_calc.sort_values(by=["날짜_sort", "sheet_row"], ascending=[True, True]).reset_index(drop=True)
        class_mapping = {
            safe_str(rm["이름"]).replace(" ", ""): (
                f"{rm['assigned_class']} 담임" if (rm["role"] in ["teacher", "pastor"] and safe_str(rm.get("assigned_class", "")))
                else safe_str(rm.get(class_col, ""))
            )
            for _, rm in df.iterrows()
        }
        df_p_calc["반"] = df_p_calc["이름"].apply(lambda x: class_mapping.get(safe_str(x).replace(" ", ""), "교역자/미등록"))
        df_p_calc["월그룹"] = df_p_calc["날짜_dt"].dt.strftime("%m월")
        unique_months = df_p_calc["월그룹"].dropna().unique()
        if len(unique_months) > 0:
            p_grid = st.columns(min(4, len(unique_months)), gap="small")
            for idx_m, m_val in enumerate(unique_months):
                with p_grid[idx_m % len(p_grid)]:
                    with st.container(border=True):
                        st.markdown(f"<h5 style='color:#0366d6; margin:0 0 6px 0;'>✨ {m_val}</h5>", unsafe_allow_html=True)
                        for _, r_p in df_p_calc[df_p_calc["월그룹"] == m_val].iterrows():
                            d_text = f"{r_p['날짜_dt'].day}일" if pd.notnull(r_p["날짜_dt"]) else safe_str(r_p.get("날짜", ""))
                            st.markdown(f"**{d_text}** · {esc(r_p['이름'])} <span style='font-size:0.82rem; color:gray;'>({esc(r_p['반'])})</span>", unsafe_allow_html=True)
    else:
        st.info("등록된 기도순서 일정이 없습니다.")

    st.divider()
    p_sub = render_sub_radio("p_sub", ["👀 보기", "➕ 등록", "📝 수정", "🚨 삭제"])

    if p_sub == "👀 보기" and not df_p_calc.empty:
        st.dataframe(df_p_calc[["날짜", "이름", "반", "비고"]], use_container_width=True, hide_index=True)
    elif p_sub == "➕ 등록":
        if not df_p_calc.empty:
            st.caption("📋 최근 등록된 기도순서 (날짜순)")
            st.dataframe(df_p_calc[["날짜", "이름", "반", "비고"]].tail(5), use_container_width=True, hide_index=True)
        with st.form(f"add_prayer_{current_year}"):
            new_p_date = st.date_input("기도 일자", datetime.date.today()).strftime("%Y-%m-%d")
            registered_names = sorted(list(df["이름"].dropna().unique()))
            new_p_name = st.selectbox("기도자 선택", registered_names) if registered_names else st.text_input("기도자 이름")
            new_p_memo = st.text_input("비고")
            if st.form_submit_button("💾 저장 (날짜순 정렬)", type="primary", use_container_width=True):
                try:
                    with st.spinner("저장 및 정렬 중..."):
                        gs_retry(ws_p.append_row, [str(len(df_p) + 1), new_p_date, new_p_name, new_p_memo.strip()])
                        sync_sheet_sorted_by_date(ws_p, min_cols=4)
                    finish_and_return("✅ 기도순서 기록 완료!", "p_sub", "👀 보기")
                except Exception as err:
                    st.error(f"❌ 저장 실패: {format_api_error(err)}")
    elif p_sub == "📝 수정" and not df_p_calc.empty:
        p_options = ["선택"] + df_p_calc.apply(lambda r: f"[{r.get('날짜', '')}] {r.get('이름', '')}", axis=1).tolist()
        sel_p_idx = st.selectbox("수정 대상", range(len(p_options)), format_func=lambda x: p_options[x])
        if sel_p_idx > 0:
            target_p = df_p_calc.iloc[sel_p_idx - 1]
            with st.form(f"edit_prayer_{current_year}_{target_p['sheet_row']}"):
                e_p_date = st.date_input("일자", parse_date_safe(target_p.get("날짜", ""))).strftime("%Y-%m-%d")
                e_p_name = st.text_input("기도자", value=safe_str(target_p.get("이름", "")))
                e_p_memo = st.text_input("비고", value=safe_str(target_p.get("비고", "")))
                if st.form_submit_button("💾 수정 (날짜순 정렬)", type="primary", use_container_width=True):
                    try:
                        with st.spinner("수정 및 정렬 중..."):
                            r_idx = int(target_p["sheet_row"])
                            chunked_update(ws_p, [gspread.Cell(r_idx, 2, e_p_date), gspread.Cell(r_idx, 3, e_p_name.strip()), gspread.Cell(r_idx, 4, e_p_memo.strip())])
                            sync_sheet_sorted_by_date(ws_p, min_cols=4)
                        finish_and_return("✅ 기도순서 수정 완료!", "p_sub", "👀 보기")
                    except Exception as err:
                        st.error(f"❌ 수정 실패: {format_api_error(err)}")
    elif p_sub == "🚨 삭제" and not df_p_calc.empty:
        p_options = ["선택"] + df_p_calc.apply(lambda r: f"[{r.get('날짜', '')}] {r.get('이름', '')}", axis=1).tolist()
        sel_p_idx = st.selectbox("삭제 대상", range(len(p_options)), format_func=lambda x: p_options[x], key="del_p")
        if st.button("🚨 삭제 실행", type="primary", use_container_width=True) and sel_p_idx > 0:
            try:
                with st.spinner("삭제 및 재정렬 중..."):
                    gs_retry(ws_p.delete_rows, int(df_p_calc.iloc[sel_p_idx - 1]["sheet_row"]))
                    sync_sheet_sorted_by_date(ws_p, min_cols=4)
                finish_and_return("✅ 기도순서 삭제 완료!", "p_sub", "👀 보기")
            except Exception as err:
                st.error(f"❌ 삭제 실패: {format_api_error(err)}")

elif st.session_state["current_menu"] == "📝 주보":
    st.markdown(f"#### 📝 {current_year}년 주보 조회 및 등록/수정")
    week_choice = st.selectbox(
        "주보 주차 선택", list(range(1, 53)),
        index=max(0, min(51, int(st.session_state.get("selected_bulletin_week", 1)) - 1)),
        format_func=lambda wn: f"{wn}주 ({(start_date + datetime.timedelta(days=(wn - 1) * 7)).strftime('%Y-%m-%d')})",
    )
    st.session_state["selected_bulletin_week"] = week_choice
    w_str = f"{week_choice}주"
    d_str = (start_date + datetime.timedelta(days=(week_choice - 1) * 7)).strftime("%Y-%m-%d")

    existing_data = df_b[df_b["주차"] == w_str] if not df_b.empty and "주차" in df_b.columns else pd.DataFrame()
    old_img1 = safe_str(existing_data.iloc[0].get("주보이미지1", "")) if not existing_data.empty else ""
    old_img2 = safe_str(existing_data.iloc[0].get("주보이미지2", "")) if not existing_data.empty else ""
    old_memo = safe_str(existing_data.iloc[0].get("비고", "")) if not existing_data.empty else ""

    b_view_col, b_edit_col = st.columns([1.2, 1], gap="medium")
    with b_view_col:
        with st.container(border=True):
            st.markdown(f"##### 👀 {w_str} ({d_str}) 주보 보기")
            if old_memo:
                st.info(f"📝 비고: {old_memo}")
            t1, t2 = st.tabs(["앞면 (1쪽)", "뒷면 (2쪽)"])
            for tab_obj, img_u, side_lbl in [(t1, old_img1, "앞면"), (t2, old_img2, "뒷면")]:
                with tab_obj:
                    cu = normalize_media_url(img_u)
                    if cu.startswith("http"):
                        st.markdown(f"<a href='{cu}' target='_blank'><img src='{cu}' class='media-thumb' style='max-height:60vh; margin:auto; display:block;'></a>", unsafe_allow_html=True)
                    else:
                        st.caption(f"등록된 {side_lbl} 이미지가 없습니다.")

    with b_edit_col:
        with st.container(border=True):
            st.markdown(f"##### ✏️ {w_str} 주보 등록 / 수정")
            b1_key, b2_key = f"b1_{current_year}_{w_str}", f"b2_{current_year}_{w_str}"
            staged_b1 = photo_picker_stable("📎 앞면 사진 선택 (1쪽)", "앞면 촬영", b1_key, multiple=False)
            staged_b2 = photo_picker_stable("📎 뒷면 사진 선택 (2쪽)", "뒷면 촬영", b2_key, multiple=False)

            with st.form(f"bulletin_integrated_form_{current_year}_{w_str}"):
                memo_in = st.text_input("📝 비고", value=old_memo)
                if st.form_submit_button("💾 주보 저장", type="primary", use_container_width=True):
                    try:
                        with st.spinner("저장 중..."):
                            url1 = (upload_staged_media(staged_b1, f"{current_year}_주보_{w_str}_1") or old_img1) if staged_b1 else old_img1
                            url2 = (upload_staged_media(staged_b2, f"{current_year}_주보_{w_str}_2") or old_img2) if staged_b2 else old_img2
                            now_str = str(datetime.datetime.now())
                            if not existing_data.empty:
                                row_idx = int(existing_data.iloc[0]["sheet_row"])
                                chunked_update(ws_b, [gspread.Cell(row_idx, 3, url1), gspread.Cell(row_idx, 4, url2), gspread.Cell(row_idx, 5, memo_in.strip()), gspread.Cell(row_idx, 6, now_str)])
                            else:
                                gs_retry(ws_b.append_row, [w_str, d_str, url1, url2, memo_in.strip(), now_str])
                        finish_and_return(f"✅ {w_str} 주보 저장 완료!", reset_media_keys=[b1_key, b2_key])
                    except Exception as err:
                        st.error(f"❌ 주보 저장 실패: {format_api_error(err)}")

            if not existing_data.empty and st.button("🗑️ 이 주차 주보 삭제", use_container_width=True, key=f"del_b_{w_str}"):
                try:
                    gs_retry(ws_b.delete_rows, int(existing_data.iloc[0]["sheet_row"]))
                    finish_and_return(f"🗑️ {w_str} 주보 삭제 완료!")
                except Exception as err:
                    st.error(f"❌ 삭제 실패: {format_api_error(err)}")

elif st.session_state["current_menu"] == "⚙️ 행사":
    st.markdown(f"#### ⚙️ {current_year}년 행사 기록")
    e_sub = render_sub_radio("e_sub", ["📂 보기 및 PDF", "➕ 등록", "📝 수정", "🚨 삭제"])

    def get_photo_url_safe(row_obj, idx_num):
        target_key = f"사진{idx_num}"
        if target_key in row_obj and safe_str(row_obj.get(target_key, "")):
            return safe_str(row_obj.get(target_key, ""))
        for k in row_obj.keys():
            if re.sub(r"\s+", "", str(k)) == target_key:
                return safe_str(row_obj.get(k, ""))
        return ""

    def format_event(row_id):
        if row_id == "선택":
            return "선택"
        match = df_act[df_act["sheet_row"] == row_id]
        return f"{safe_str(match.iloc[0].get('날짜', ''))} | {safe_str(match.iloc[0].get('활동명', ''))}" if not match.empty else "알 수 없음"

    sorted_act_df = pd.DataFrame()
    if not df_act.empty and "날짜" in df_act.columns:
        sorted_act_df = df_act.copy()
        sorted_act_df["sort_date"] = sorted_act_df["날짜"].apply(parse_date_for_sort)
        sorted_act_df = sorted_act_df.sort_values(by=["sort_date", "sheet_row"], ascending=[True, True]).reset_index(drop=True)

    if e_sub == "📂 보기 및 PDF":
        if not sorted_act_df.empty:
            html_event_all = build_event_a4_html(sorted_act_df, f"{current_year}년 슈팅스타 유년부 행사 기록 보고서", get_photo_url_safe, include_summary=True)
            st.download_button(
                "📄 전체 행사 A4 보고서 다운로드 (1월→12월 · 행사당 1페이지)",
                data=html_event_all.encode("utf-8"), file_name=f"{current_year}_행사기록_A4보고서.html",
                mime="text/html", use_container_width=True, type="primary",
            )

            for idx_row, row in sorted_act_df.iterrows():
                ev_date_txt, ev_name_txt = safe_str(row.get("날짜", "")), safe_str(row.get("활동명", ""))
                with st.expander(f"📅 {ev_date_txt} | {ev_name_txt}"):
                    if safe_str(row.get("세부내용", "")):
                        st.write(f"**내용**: {safe_str(row.get('세부내용', ''))}")
                    if safe_str(row.get("공지사항", "")):
                        st.markdown(f"<span style='color:#d32f2f; font-weight:700;'>공지:</span> {esc(row.get('공지사항', ''))}", unsafe_allow_html=True)

                    v_urls = [get_photo_url_safe(row, i) for i in range(1, 16) if get_photo_url_safe(row, i).startswith("http")]
                    if v_urls:
                        img_parts, vid_parts = [], []
                        for media_url in v_urls:
                            clean_u = normalize_media_url(media_url)
                            if is_video_url(media_url):
                                m_id = re.search(r"/d/([a-zA-Z0-9_-]+)", clean_u) or re.search(r"id=([a-zA-Z0-9_-]+)", clean_u)
                                if m_id:
                                    vid_parts.append(f'<div class="video-box"><iframe src="https://drive.google.com/file/d/{m_id.group(1)}/preview" allow="autoplay"></iframe></div>')
                                else:
                                    vid_parts.append(f'<div class="video-box"><video src="{clean_u}" controls playsinline preload="metadata"></video></div>')
                            else:
                                img_parts.append(f'<a href="{clean_u}" target="_blank" class="event-photo-tile"><img src="{clean_u}" loading="lazy"></a>')
                        st.markdown((f'<div class="event-photo-grid">{"".join(img_parts)}</div>' if img_parts else "") + "".join(vid_parts), unsafe_allow_html=True)

                    single_html = build_event_a4_html(sorted_act_df.iloc[[idx_row]], f"{ev_date_txt} {ev_name_txt}", get_photo_url_safe, include_summary=False)
                    safe_fn = re.sub(r"[^a-zA-Z0-9ㄱ-ㅣ가-힣_-]", "_", f"{ev_date_txt}_{ev_name_txt}") or f"event_{idx_row + 1}"
                    st.download_button("🖨️ 이 행사만 A4 보고서 저장 (HTML)", data=single_html.encode("utf-8"), file_name=f"{safe_fn}.html", mime="text/html", key=f"dl_ev_single_{current_year}_{row['sheet_row']}", use_container_width=True)
        else:
            st.info("등록된 행사 기록이 없습니다.")

    elif e_sub == "➕ 등록":
        if not sorted_act_df.empty:
            with st.expander("📋 최근 등록된 행사 보기 (작성 기준 참고)", expanded=False):
                for _, r_prev in sorted_act_df.tail(5).iterrows():
                    st.markdown(f"- **{safe_str(r_prev.get('날짜', ''))}** | {safe_str(r_prev.get('활동명', ''))} : {safe_str(r_prev.get('세부내용', ''))[:80]}")

        ev_add_key = f"new_e_{current_year}"
        staged_ev_media = photo_picker_stable("📎 사진/동영상 선택 (앨범에서 최대 15개)", "행사 사진 촬영 (1장 추가)", ev_add_key, multiple=True)

        with st.form(f"new_e_form_{current_year}"):
            a_d = st.date_input("날짜", datetime.date.today())
            a_t = st.text_input("행사명 (필수)")
            a_c = st.text_area("내용")
            a_n = st.text_input("공지사항")
            if st.form_submit_button("💾 행사 저장", type="primary", use_container_width=True):
                if not a_t.strip():
                    st.error("행사명을 입력해주세요.")
                else:
                    try:
                        with st.spinner("저장 및 사진 업로드 중..."):
                            urls = [""] * 15
                            for idx_f, item_f in enumerate(staged_ev_media[:15]):
                                up_url = upload_staged_media(item_f, a_t)
                                if up_url:
                                    urls[idx_f] = up_url
                            act_h = safe_get_headers(ws_act, list(df_act.columns) if not df_act.empty else [])
                            h_map = {str(h).strip(): idx for idx, h in enumerate(act_h)}
                            new_row = [""] * len(act_h)
                            for k, v in [("날짜", a_d.strftime("%Y-%m-%d")), ("활동명", a_t.strip()), ("세부내용", a_c), ("공지사항", a_n), ("등록일", str(datetime.datetime.now()))]:
                                if k in h_map:
                                    new_row[h_map[k]] = v
                            for k in range(1, 16):
                                if f"사진{k}" in h_map:
                                    new_row[h_map[f"사진{k}"]] = urls[k - 1]
                            gs_retry(ws_act.append_row, new_row)
                        finish_and_return(f"✅ '{a_t.strip()}' 행사 등록 완료!", "e_sub", "📂 보기 및 PDF", reset_media_keys=ev_add_key)
                    except Exception as err:
                        st.error(f"❌ 행사 저장 실패: {format_api_error(err)}")

    elif e_sub == "📝 수정" and not sorted_act_df.empty:
        sel_edit = st.selectbox("수정할 행사 (1월→12월 순)", ["선택"] + sorted_act_df["sheet_row"].tolist(), format_func=format_event)
        if sel_edit != "선택":
            t_row_id = int(sel_edit)
            t_event = df_act[df_act["sheet_row"] == t_row_id].iloc[0]
            existing_urls = [get_photo_url_safe(t_event, i) for i in range(1, 16)]

            ev_ed_key = f"ed_e_{current_year}_{t_row_id}"
            staged_ed_media = photo_picker_stable("📎 추가할 사진/동영상 선택 (빈 슬롯에 자동 추가)", "행사 사진 추가 촬영", ev_ed_key, multiple=True)

            with st.form(f"edit_event_{current_year}_{t_row_id}"):
                e_d = st.date_input("날짜", value=parse_date_safe(t_event.get("날짜", "")))
                e_t = st.text_input("행사명", value=safe_str(t_event.get("활동명", "")))
                e_c = st.text_area("내용", value=safe_str(t_event.get("세부내용", "")))
                e_n = st.text_input("공지", value=safe_str(t_event.get("공지사항", "")))

                del_flags = [False] * 15
                registered_indices = [idx_u for idx_u, u in enumerate(existing_urls) if u.startswith("http")]
                if registered_indices:
                    with st.expander(f"🖼️ 기존 첨부 사진 관리 ({len(registered_indices)}개 — 삭제할 항목 선택)", expanded=False):
                        for idx_u in registered_indices:
                            cl_u = normalize_media_url(existing_urls[idx_u])
                            p1, p2 = st.columns([1.2, 2.8], gap="small")
                            if not is_video_url(existing_urls[idx_u]):
                                p1.markdown(f"<img src='{cl_u}' style='width:100%; max-height:64px; object-fit:cover; border-radius:6px;'>", unsafe_allow_html=True)
                            else:
                                p1.caption("🎬 동영상")
                            del_flags[idx_u] = p2.checkbox(f"{idx_u + 1}번 미디어 삭제", key=f"del_ev_m_{t_row_id}_{idx_u}")

                if st.form_submit_button("📝 수정 저장", type="primary", use_container_width=True):
                    try:
                        with st.spinner("저장 중..."):
                            final_urls = ["" if del_flags[i] else existing_urls[i] for i in range(15)]
                            if staged_ed_media:
                                empty_slots = [idx_e for idx_e, val_u in enumerate(final_urls) if not val_u.startswith("http")]
                                for item_f, slot_i in zip(staged_ed_media, empty_slots):
                                    up_u = upload_staged_media(item_f, e_t)
                                    if up_u:
                                        final_urls[slot_i] = up_u
                            act_h = safe_get_headers(ws_act, list(df_act.columns) if not df_act.empty else [])
                            update_map = {"날짜": e_d.strftime("%Y-%m-%d"), "활동명": e_t.strip(), "세부내용": e_c, "공지사항": e_n}
                            for k in range(1, 16):
                                update_map[f"사진{k}"] = final_urls[k - 1]
                            cells_to_update = [gspread.Cell(t_row_id, act_h.index(k) + 1, str(v)) for k, v in update_map.items() if k in act_h]
                            if cells_to_update:
                                chunked_update(ws_act, cells_to_update)
                        finish_and_return(f"✅ '{e_t}' 행사 수정 완료!", "e_sub", "📂 보기 및 PDF", reset_media_keys=ev_ed_key)
                    except Exception as err:
                        st.error(f"❌ 수정 실패: {format_api_error(err)}")

    elif e_sub == "🚨 삭제" and not sorted_act_df.empty:
        sel_del = st.selectbox("삭제할 행사 (1월→12월 순)", ["선택"] + sorted_act_df["sheet_row"].tolist(), format_func=format_event, key="del_e")
        if st.button("🚨 삭제 실행", type="primary", use_container_width=True) and sel_del != "선택":
            try:
                gs_retry(ws_act.delete_rows, int(sel_del))
                finish_and_return("✅ 행사 삭제 완료!", "e_sub", "📂 보기 및 PDF")
            except Exception as err:
                st.error(f"❌ 삭제 실패: {format_api_error(err)}")

elif st.session_state["current_menu"] == "📊 통계":
    st.markdown(f"#### 📊 {current_year}년 통계 및 누적 출석")
    st.markdown(
        f"<div class='summary-strip'>"
        f"<div class='summary-chip'>재적학생 <b>{st_count + new_count}</b></div>"
        f"<div class='summary-chip'>교사·교역 <b>{tc_count + ps_count}</b></div>"
        f"<div class='summary-chip'>비활성 <b>{total_inact}</b></div>"
        f"<div class='summary-chip highlight'>활동총합 <b>{active_sum_calc}</b></div></div>",
        unsafe_allow_html=True,
    )

    st.markdown("##### 📅 주차별 출석 통계")
    if not df_stat.empty and "주차" in df_stat.columns:
        df_stat_calc = df_stat.copy()
        df_stat_calc["주차표시"] = df_stat_calc["주차"].apply(format_week_display)
        df_stat_calc["sort_date"] = df_stat_calc["주차"].apply(get_date_from_week_str)
        df_stat_calc = df_stat_calc.sort_values(by="sort_date", ascending=False).drop(columns=["sort_date"])

        rename_dict = {
            "학생재적": "유년부 재적", "학생출석": "유년부 출석", "출석": "유년부 출석",
            "새친구추가예배": "추가", "총합계": "총합", "유년부합계": "유년부 합계",
            "추가입력(비고)": "비고", "내용(비고)": "행사명",
        }
        df_stat_renamed = df_stat_calc.rename(columns=rename_dict)
        df_stat_renamed.columns = [str(c).strip() for c in df_stat_renamed.columns]
        df_stat_renamed = df_stat_renamed.loc[:, ~df_stat_renamed.columns.duplicated()]
        for col in ["유년부 재적", "유년부 출석", "추가", "유년부 합계", "교사재적", "교사출석", "총합"]:
            if col in df_stat_renamed.columns:
                df_stat_renamed[col] = df_stat_renamed[col].apply(parse_int_safe).astype(int)

        preferred_order = ["주차표시", "주차", "행사명", "유년부 재적", "유년부 출석", "추가", "유년부 합계", "교사재적", "교사출석", "총합", "비고", "업데이트일시"]
        actual_order = [c for c in preferred_order if c in df_stat_renamed.columns] + [c for c in df_stat_renamed.columns if c not in preferred_order and c != "sheet_row"]
        df_stat_display = df_stat_renamed[actual_order]

        def highlight_stat_cells(row):
            if parse_int_safe(row.get("유년부 출석", -1)) == 0:
                return ["background-color: #ffebee; color: #d32f2f; font-weight: bold;" for _ in row.index]
            styles = ["" for _ in row.index]
            for target_col in ["유년부 합계", "총합"]:
                if target_col in row.index:
                    styles[row.index.get_loc(target_col)] = "background-color: #e3f2fd; color: #0366d6; font-weight: 800;"
            return styles

        st.dataframe(df_stat_display.style.apply(highlight_stat_cells, axis=1), use_container_width=True, hide_index=True)
        st.download_button("📥 주차별 통계 CSV 다운로드", data=df_stat_display.to_csv(index=False).encode("utf-8-sig"), file_name=f"{current_year}_주차별통계.csv", mime="text/csv", use_container_width=True)
    else:
        st.info("기록된 주차별 통계가 없습니다.")

    st.divider()
    st.markdown("##### 👤 개인별 누적 출석")
    include_inact_stat = st.checkbox("비활성 인원 누적 출석 포함", value=False)
    report_df = df.copy() if include_inact_stat else df[~df["is_inactive"]].copy()
    week_cols = [c for c in report_df.columns if str(c).endswith("주") or re.match(r"^\d{4}-\d{2}-\d{2}$", str(c))]
    report_df["출석수"] = report_df[week_cols].apply(lambda x: x.astype(str).str.strip().eq("1").sum(), axis=1) if week_cols else 0

    student_top = report_df[(report_df["role"] == "student") & (report_df["출석수"] > 0)]
    if not student_top.empty:
        top_scores = sorted(student_top["출석수"].unique(), reverse=True)[:3]
        medals = ["🥇", "🥈", "🥉"]
        top_lines = [f"<div style='margin-bottom:3px;'>{medals[i]} <b>{sc}회</b> : {esc(', '.join(student_top[student_top['출석수'] == sc]['이름'].tolist()))}</div>" for i, sc in enumerate(top_scores)]
        st.markdown(f"<div style='background-color:#f1f8ff; padding:10px 12px; border-radius:10px; margin-bottom:10px;'><div style='color:#0366d6; font-weight:800; margin-bottom:5px;'>🏆 학생 출석 TOP 3</div>{''.join(top_lines)}</div>", unsafe_allow_html=True)

    cumul_table = report_df[[class_col, "이름", "구분", "출석수"]].sort_values(by=["출석수", "이름"], ascending=[False, True])
    st.dataframe(cumul_table, use_container_width=True, hide_index=True)
    st.download_button("📥 개인별 누적 출석 CSV 다운로드", data=cumul_table.to_csv(index=False).encode("utf-8-sig"), file_name=f"{current_year}_개인별누적출석.csv", mime="text/csv", use_container_width=True)

elif st.session_state["current_menu"] == "🧾 비용집행관리" and is_admin_user:
    st.markdown(f"#### 🧾 {current_year}년 비용집행관리")
    df_r_calc = pd.DataFrame()
    if not df_r.empty and "날짜" in df_r.columns:
        df_r_calc = df_r.copy()
        df_r_calc["날짜_sort"] = df_r_calc["날짜"].apply(parse_date_for_sort)
        df_r_calc["날짜_dt"] = pd.to_datetime(df_r_calc["날짜"], errors="coerce")
        df_r_calc["비용_num"] = df_r_calc["비용"].apply(parse_int_safe)
        df_r_calc = df_r_calc.sort_values(by=["날짜_sort", "sheet_row"], ascending=[True, True]).reset_index(drop=True)

        curr_m_start = datetime.date.today().replace(day=1)
        monthly_cost = df_r_calc[df_r_calc["날짜_dt"].dt.date >= curr_m_start]["비용_num"].sum()
        total_cost = df_r_calc["비용_num"].sum()
        st.markdown(
            f"<div class='summary-strip'>"
            f"<div class='summary-chip'>{curr_m_start.month}월 집행액 <b>{format_won(monthly_cost)}</b></div>"
            f"<div class='summary-chip highlight'>누적 집행액 <b>{format_won(total_cost)}</b></div></div>",
            unsafe_allow_html=True,
        )

    r_sub = render_sub_radio("rcpt_sub", ["👀 조회", "➕ 등록", "📝 수정", "🚨 삭제"])

    if r_sub == "👀 조회":
        if not df_r_calc.empty:
            s_c1, s_c2 = st.columns([2, 1.4], gap="small")
            sort_dir = s_c1.radio("정렬 순서", ["🔼 날짜순 (오래된순)", "🔽 최신 날짜순"], horizontal=True, label_visibility="collapsed", key="rcpt_sort_dir")
            if s_c2.button("🔄 시트 날짜순 정리", use_container_width=True):
                try:
                    with st.spinner("구글 시트를 날짜순으로 정렬 중..."):
                        sync_sheet_sorted_by_date(ws_r, min_cols=7)
                    finish_and_return("✅ 영수증 시트를 날짜순으로 정렬했습니다!", "rcpt_sub", "👀 조회")
                except Exception as err:
                    st.error(f"❌ 정렬 실패: {format_api_error(err)}")

            valid_r_dates = df_r_calc["날짜_dt"].dropna()
            min_d = valid_r_dates.min().date() if not valid_r_dates.empty else datetime.date.today()
            max_d = valid_r_dates.max().date() if not valid_r_dates.empty else datetime.date.today()

            f_c1, f_c2 = st.columns([1.3, 1.2], gap="small")
            date_range = f_c1.date_input("조회 기간", value=(min_d, max_d), key=f"rcpt_dr_{current_year}")
            rcpt_kw = f_c2.text_input("구매처/내용 검색", placeholder="검색어 입력", key=f"rcpt_kw_{current_year}")
            s_date, e_date = (date_range[0], date_range[1]) if (isinstance(date_range, (list, tuple)) and len(date_range) == 2) else ((date_range[0], date_range[0]) if (isinstance(date_range, (list, tuple)) and len(date_range) == 1) else (min_d, max_d))

            filtered_r = df_r_calc[df_r_calc["날짜_dt"].isna() | ((df_r_calc["날짜_dt"].dt.date >= s_date) & (df_r_calc["날짜_dt"].dt.date <= e_date))].copy()
            if rcpt_kw.strip():
                kw = rcpt_kw.strip()
                filtered_r = filtered_r[filtered_r["구매처"].astype(str).str.contains(kw, case=False, na=False) | filtered_r["내용"].astype(str).str.contains(kw, case=False, na=False) | filtered_r["비고"].astype(str).str.contains(kw, case=False, na=False)]

            is_asc = sort_dir == "🔼 날짜순 (오래된순)"
            disp_sorted = filtered_r.sort_values(by=["날짜_sort", "sheet_row"], ascending=[is_asc, is_asc]).copy()

            if not disp_sorted.empty:
                disp_sorted["순번"] = range(1, len(disp_sorted) + 1)
                disp_sorted["비용표시"] = disp_sorted["비용_num"].apply(format_won)
                disp_r = disp_sorted[["순번", "날짜", "구매처", "내용", "비용표시", "비고"]].rename(columns={"순번": "번호", "비용표시": "비용"})
                st.caption(f"조회 건수: {len(disp_sorted)}건 / 기간 합계: **{format_won(disp_sorted['비용_num'].sum())}**")
                st.dataframe(disp_r, use_container_width=True, hide_index=True)

                if "영수증사진" in disp_sorted.columns:
                    rcpt_with_img = disp_sorted[disp_sorted["영수증사진"].apply(lambda x: normalize_media_url(x).startswith("http"))]
                    if not rcpt_with_img.empty:
                        with st.expander(f"🖼️ 첨부된 영수증 사진 보기 ({len(rcpt_with_img)}장)", expanded=False):
                            for _, rr in rcpt_with_img.iterrows():
                                r_img = normalize_media_url(rr.get("영수증사진", ""))
                                st.markdown(f"**[{rr['순번']}] {safe_str(rr.get('날짜', ''))} · {safe_str(rr.get('구매처', ''))} ({format_won(rr.get('비용_num', 0))})**")
                                st.markdown(f"<a href='{r_img}' target='_blank'><img src='{r_img}' class='media-thumb' style='max-height:280px; margin-bottom:10px;'></a>", unsafe_allow_html=True)

                with st.expander("📅 월별 집행 요약 보기", expanded=False):
                    m_df = df_r_calc.dropna(subset=["날짜_dt"]).copy()
                    if not m_df.empty:
                        m_df["집행월"] = m_df["날짜_dt"].dt.strftime("%Y-%m")
                        m_sum = m_df.groupby("집행월")["비용_num"].sum().reset_index().sort_values(by="집행월")
                        m_sum.columns = ["결산 월", "집행 금액"]
                        m_sum["집행 금액"] = m_sum["집행 금액"].apply(format_won)
                        st.dataframe(m_sum, use_container_width=True, hide_index=True)

                report_r = filtered_r.sort_values(by=["날짜_sort", "sheet_row"], ascending=[True, True])
                filtered_sum = int(report_r["비용_num"].sum())
                html_rcpt = (
                    "<html><head><meta charset='utf-8'><title>슈팅스타 유년부 비용집행내역</title><style>"
                    "@page { size: A4 portrait; margin: 14mm 12mm; }"
                    "body{font-family:'Malgun Gothic','Apple SD Gothic Neo',sans-serif;max-width:210mm;margin:20px auto;padding:12px;color:#222;} h1,h2{text-align:center;color:#0366d6;} "
                    ".summary{font-size:15px;font-weight:bold;text-align:right;margin-bottom:16px;border-bottom:2px solid #0366d6;padding-bottom:8px;} "
                    "table{width:100%;border-collapse:collapse;table-layout:fixed;margin-bottom:24px;} th,td{border:1px solid #ddd;padding:7px;font-size:12px;word-break:break-word;} th{background:#f1f8ff;} "
                    ".c{text-align:center;} .r{text-align:right;white-space:nowrap;} .d{text-align:center;white-space:nowrap;font-size:11px;} "
                    ".receipt-section{page-break-before:always;} .receipt-box{margin-bottom:22px;break-inside:avoid;border:1px solid #e2e8f0;padding:12px;border-radius:8px;text-align:center;} "
                    ".receipt-box img{max-width:340px;max-height:420px;width:auto;height:auto;display:block;margin:10px auto;border:1px solid #ddd;} @media print { body{margin:0;padding:0;max-width:none;} }"
                    "</style></head><body>"
                    f"<h1>{current_year}년 슈팅스타 유년부 비용집행내역</h1>"
                    f"<div class='summary'>조회 기간: {s_date} ~ {e_date} &nbsp;|&nbsp; 총합계: {filtered_sum:,}원</div>"
                    "<table><thead><tr><th style='width:7%;'>순번</th><th style='width:15%;'>날짜</th><th style='width:18%;'>구매처</th><th style='width:30%;'>내용</th><th style='width:14%;'>비용(원)</th><th style='width:16%;'>비고</th></tr></thead><tbody>"
                )
                for idx_r, (_, rr) in enumerate(report_r.iterrows(), start=1):
                    html_rcpt += f"<tr><td class='c'>{idx_r}</td><td class='d'>{esc(rr.get('날짜', ''))}</td><td class='c'>{esc(rr.get('구매처', ''))}</td><td>{esc(rr.get('내용', ''))}</td><td class='r'>{parse_int_safe(rr.get('비용_num', 0)):,}</td><td>{esc(rr.get('비고', ''))}</td></tr>"
                html_rcpt += "</tbody></table><div class='receipt-section'><h2>📸 지출 증빙 영수증 사본</h2>"
                for idx_r, (_, rr) in enumerate(report_r.iterrows(), start=1):
                    r_u = normalize_media_url(rr.get("영수증사진", ""))
                    if r_u.startswith("http"):
                        html_rcpt += f"<div class='receipt-box'><strong>[No.{idx_r}] {esc(rr.get('날짜', ''))} - {esc(rr.get('구매처', ''))} ({parse_int_safe(rr.get('비용_num', 0)):,}원)</strong><br><small>{esc(rr.get('내용', ''))} | {esc(rr.get('비고', ''))}</small><img src='{r_u}' alt='영수증'></div>"
                html_rcpt += "</div></body></html>"

                dl1, dl2 = st.columns(2, gap="small")
                dl1.download_button("📥 엑셀(CSV) 다운로드", data=disp_r.to_csv(index=False).encode("utf-8-sig"), file_name=f"{current_year}_비용집행내역_{s_date}_{e_date}.csv", mime="text/csv", use_container_width=True)
                dl2.download_button("📄 인쇄/PDF 보고서 (HTML)", data=html_rcpt.encode("utf-8"), file_name=f"{current_year}_비용집행보고서_{s_date}_{e_date}.html", mime="text/html", use_container_width=True)
            else:
                st.warning("조건에 맞는 내역이 없습니다.")
        else:
            st.info("등록된 비용 집행 내역이 없습니다.")

    elif r_sub == "➕ 등록":
        if not df_r_calc.empty:
            with st.expander("📋 최근 비용집행 내역 보기 (날짜순)", expanded=False):
                st.dataframe(df_r_calc[["날짜", "구매처", "내용", "비용", "비고"]].tail(5), use_container_width=True, hide_index=True)

        rcpt_add_key = f"new_rcpt_{current_year}"
        staged_rcpt_photo = photo_picker_stable("📎 영수증 사진 선택 (앨범/파일)", "영수증 촬영", rcpt_add_key, multiple=False)

        with st.form(f"new_rcpt_form_{current_year}"):
            rc_date = st.date_input("날짜", datetime.date.today()).strftime("%Y-%m-%d")
            rc_vendor = st.text_input("구매처")
            rc_detail = st.text_input("내용")
            rc_cost = st.number_input("비용 (원)", min_value=0, step=1000)
            rc_memo = st.text_input("비고")
            if st.form_submit_button("💾 등록 완료 (날짜순 자동정렬)", type="primary", use_container_width=True):
                if not rc_vendor.strip() or rc_cost == 0:
                    st.error("구매처와 비용을 입력해주세요.")
                else:
                    try:
                        with st.spinner("저장 및 날짜순 정렬 중..."):
                            p_url = upload_staged_media(staged_rcpt_photo, f"영수증_{rc_vendor}") if staged_rcpt_photo else ""
                            gs_retry(ws_r.append_row, [len(df_r) + 1 if not df_r.empty else 1, rc_date, rc_vendor.strip(), rc_detail.strip(), format_won(rc_cost), rc_memo.strip(), p_url])
                            sync_sheet_sorted_by_date(ws_r, min_cols=7)
                        finish_and_return(f"✅ '{rc_vendor.strip()}' 영수증 등록 및 날짜순 정렬 완료!", "rcpt_sub", "👀 조회", reset_media_keys=rcpt_add_key)
                    except Exception as err:
                        st.error(f"❌ 등록 실패: {format_api_error(err)}")

    elif r_sub == "📝 수정" and not df_r_calc.empty:
        opts = ["선택"] + df_r_calc.apply(lambda r: f"[{safe_str(r.get('날짜', ''))}] {safe_str(r.get('구매처', ''))} · {format_won(r.get('비용', 0))}", axis=1).tolist()
        sel_idx = st.selectbox("수정 대상 (날짜순)", range(len(opts)), format_func=lambda x: opts[x])
        if sel_idx > 0:
            target = df_r_calc.iloc[sel_idx - 1]
            rcpt_ed_key = f"ed_rcpt_{current_year}_{target['sheet_row']}"
            staged_ed_rcpt = photo_picker_stable("📎 영수증 사진 변경 (앨범/파일)", "영수증 재촬영", rcpt_ed_key, multiple=False)
            with st.form(f"edit_rcpt_{current_year}_{target['sheet_row']}"):
                e_d = st.date_input("날짜", parse_date_safe(target.get("날짜", ""))).strftime("%Y-%m-%d")
                e_v = st.text_input("구매처", value=safe_str(target.get("구매처", "")))
                e_dt = st.text_input("내용", value=safe_str(target.get("내용", "")))
                e_c = st.number_input("비용", value=parse_int_safe(target.get("비용", 0)), step=1000)
                e_m = st.text_input("비고", value=safe_str(target.get("비고", "")))
                if st.form_submit_button("💾 수정 저장 (날짜순 자동정렬)", type="primary", use_container_width=True):
                    try:
                        with st.spinner("저장 및 날짜순 정렬 중..."):
                            p_url = safe_str(target.get("영수증사진", ""))
                            if staged_ed_rcpt:
                                up_p = upload_staged_media(staged_ed_rcpt, f"영수증_{e_v}")
                                if up_p:
                                    p_url = up_p
                            r_idx = int(target["sheet_row"])
                            chunked_update(ws_r, [gspread.Cell(r_idx, 2, e_d), gspread.Cell(r_idx, 3, e_v.strip()), gspread.Cell(r_idx, 4, e_dt.strip()), gspread.Cell(r_idx, 5, format_won(e_c)), gspread.Cell(r_idx, 6, e_m.strip()), gspread.Cell(r_idx, 7, p_url)])
                            sync_sheet_sorted_by_date(ws_r, min_cols=7)
                        finish_and_return("✅ 영수증 수정 및 날짜순 정렬 완료!", "rcpt_sub", "👀 조회", reset_media_keys=rcpt_ed_key)
                    except Exception as err:
                        st.error(f"❌ 수정 실패: {format_api_error(err)}")

    elif r_sub == "🚨 삭제" and not df_r_calc.empty:
        opts = ["선택"] + df_r_calc.apply(lambda r: f"[{safe_str(r.get('날짜', ''))}] {safe_str(r.get('구매처', ''))} · {format_won(r.get('비용', 0))}", axis=1).tolist()
        sel_idx = st.selectbox("삭제 대상 (날짜순)", range(len(opts)), format_func=lambda x: opts[x], key="del_r")
        if st.button("🚨 삭제 실행", type="primary", use_container_width=True) and sel_idx > 0:
            try:
                with st.spinner("삭제 및 번호 재정렬 중..."):
                    gs_retry(ws_r.delete_rows, int(df_r_calc.iloc[sel_idx - 1]["sheet_row"]))
                    sync_sheet_sorted_by_date(ws_r, min_cols=7)
                finish_and_return("✅ 영수증 삭제 완료!", "rcpt_sub", "👀 조회")
            except Exception as err:
                st.error(f"❌ 삭제 실패: {format_api_error(err)}")

elif st.session_state["current_menu"] == "💰 교사 회비 사용내역" and is_admin_user:
    st.markdown(f"#### 💰 {current_year}년 교사 회비 장부")
    total_in = df_in["입금액"].apply(parse_int_safe).sum() if not df_in.empty and "입금액" in df_in.columns else 0
    total_out = df_out["지출액"].apply(parse_int_safe).sum() if not df_out.empty and "지출액" in df_out.columns else 0
    balance = total_in - total_out

    st.markdown(
        f"<div class='summary-strip'>"
        f"<div class='summary-chip'>🟢 수입 <b>{format_won(total_in)}</b></div>"
        f"<div class='summary-chip'>🔴 지출 <b>{format_won(total_out)}</b></div>"
        f"<div class='summary-chip highlight'>💲 잔액 <b>{format_won(balance)}</b></div></div>",
        unsafe_allow_html=True,
    )

    df_in_sorted = pd.DataFrame()
    if not df_in.empty and "날짜" in df_in.columns:
        df_in_sorted = df_in.copy()
        df_in_sorted["날짜_sort"] = df_in_sorted["날짜"].apply(parse_date_for_sort)
        df_in_sorted = df_in_sorted.sort_values(by=["날짜_sort", "sheet_row"], ascending=[True, True]).reset_index(drop=True)

    df_out_sorted = pd.DataFrame()
    if not df_out.empty and "날짜" in df_out.columns:
        df_out_sorted = df_out.copy()
        df_out_sorted["날짜_sort"] = df_out_sorted["날짜"].apply(parse_date_for_sort)
        df_out_sorted = df_out_sorted.sort_values(by=["날짜_sort", "sheet_row"], ascending=[True, True]).reset_index(drop=True)

    l_sub = render_sub_radio("dues_sub", ["👀 전체 조회", "➕ 등록", "📝 수정", "🚨 삭제"])

    if l_sub == "👀 전체 조회":
        col_l1, col_l2 = st.columns(2, gap="small")
        with col_l1:
            st.markdown("##### 📥 수입 내역")
            if not df_in_sorted.empty:
                disp_in = df_in_sorted[["날짜", "입금자명", "입금액", "비고"]].copy()
                disp_in["입금액"] = disp_in["입금액"].apply(format_won)
                st.dataframe(disp_in, use_container_width=True, hide_index=True)
                st.download_button("📥 수입내역 CSV", data=disp_in.to_csv(index=False).encode("utf-8-sig"), file_name=f"{current_year}_회비_수입내역.csv", mime="text/csv", use_container_width=True)
            else:
                st.info("수입 내역이 없습니다.")
        with col_l2:
            st.markdown("##### 📤 지출 내역")
            if not df_out_sorted.empty:
                disp_out = df_out_sorted[["날짜", "내용", "지출액", "비고"]].copy()
                disp_out["지출액"] = disp_out["지출액"].apply(format_won)
                st.dataframe(disp_out, use_container_width=True, hide_index=True)
                st.download_button("📤 지출내역 CSV", data=disp_out.to_csv(index=False).encode("utf-8-sig"), file_name=f"{current_year}_회비_지출내역.csv", mime="text/csv", use_container_width=True)
            else:
                st.info("지출 내역이 없습니다.")

        if not df_out_sorted.empty and "영수증사진" in df_out_sorted.columns:
            out_with_img = df_out_sorted[df_out_sorted["영수증사진"].apply(lambda x: normalize_media_url(x).startswith("http"))]
            if not out_with_img.empty:
                with st.expander(f"🖼️ 회비 지출 영수증 보기 ({len(out_with_img)}장)", expanded=False):
                    for _, ro in out_with_img.iterrows():
                        o_u = normalize_media_url(ro.get("영수증사진", ""))
                        st.markdown(f"**{safe_str(ro.get('날짜', ''))} · {safe_str(ro.get('내용', ''))} ({format_won(ro.get('지출액', 0))})**")
                        st.markdown(f"<a href='{o_u}' target='_blank'><img src='{o_u}' class='media-thumb' style='max-height:260px; margin-bottom:10px;'></a>", unsafe_allow_html=True)

        html_ledger = (
            "<html><head><meta charset='utf-8'><title>교사 회비 사용내역 보고서</title><style>"
            "@page { size: A4 portrait; margin: 14mm 12mm; }"
            "body{font-family:'Malgun Gothic','Apple SD Gothic Neo',sans-serif;max-width:210mm;margin:20px auto;padding:12px;color:#222;} h1,h2{text-align:center;color:#0366d6;} "
            ".summary-box{padding:12px;background:#f1f8ff;border:1px solid #cce5ff;border-radius:8px;margin-bottom:20px;font-weight:bold;text-align:center;} "
            "table{width:100%;border-collapse:collapse;table-layout:fixed;margin-bottom:22px;} th,td{border:1px solid #ddd;padding:7px;font-size:12px;word-break:break-word;} th{background:#f1f8ff;} "
            ".c{text-align:center;} .r{text-align:right;white-space:nowrap;} .d{text-align:center;white-space:nowrap;font-size:11px;} "
            ".receipt-section{page-break-before:always;} .receipt-box{margin-bottom:22px;break-inside:avoid;border:1px solid #e2e8f0;padding:12px;border-radius:8px;text-align:center;} "
            ".receipt-box img{max-width:340px;max-height:420px;width:auto;height:auto;display:block;margin:10px auto;border:1px solid #ddd;} @media print { body{margin:0;padding:0;max-width:none;} }"
            "</style></head><body>"
            f"<h1>{current_year}년 교사 회비 사용내역 보고서</h1>"
            f"<div class='summary-box'>출력일: {datetime.date.today()} &nbsp;|&nbsp; 누적 수입: {format_won(total_in)} &nbsp;|&nbsp; 누적 지출: {format_won(total_out)} &nbsp;|&nbsp; 현재 잔액: {format_won(balance)}</div>"
            "<h2>📥 1. 회비 입금 내역</h2><table><thead><tr><th style='width:8%;'>순번</th><th style='width:16%;'>날짜</th><th style='width:22%;'>입금자명</th><th style='width:18%;'>입금액(원)</th><th style='width:36%;'>비고</th></tr></thead><tbody>"
        )
        if not df_in_sorted.empty:
            for idx_i, (_, ri) in enumerate(df_in_sorted.iterrows(), start=1):
                html_ledger += f"<tr><td class='c'>{idx_i}</td><td class='d'>{esc(ri.get('날짜', ''))}</td><td class='c'>{esc(ri.get('입금자명', ''))}</td><td class='r'>{parse_int_safe(ri.get('입금액', 0)):,}</td><td>{esc(ri.get('비고', ''))}</td></tr>"
        else:
            html_ledger += "<tr><td colspan='5' class='c'>입금 내역이 없습니다.</td></tr>"
        html_ledger += "</tbody></table><h2>📤 2. 회비 지출 내역</h2><table><thead><tr><th style='width:8%;'>순번</th><th style='width:16%;'>날짜</th><th style='width:34%;'>내용</th><th style='width:18%;'>지출액(원)</th><th style='width:24%;'>비고</th></tr></thead><tbody>"
        if not df_out_sorted.empty:
            for idx_o, (_, ro) in enumerate(df_out_sorted.iterrows(), start=1):
                html_ledger += f"<tr><td class='c'>{idx_o}</td><td class='d'>{esc(ro.get('날짜', ''))}</td><td>{esc(ro.get('내용', ''))}</td><td class='r'>{parse_int_safe(ro.get('지출액', 0)):,}</td><td>{esc(ro.get('비고', ''))}</td></tr>"
        else:
            html_ledger += "<tr><td colspan='5' class='c'>지출 내역이 없습니다.</td></tr>"
        html_ledger += "</tbody></table><div class='receipt-section'><h2>📸 3. 회비 지출 영수증 사본</h2>"
        if not df_out_sorted.empty and "영수증사진" in df_out_sorted.columns:
            for idx_o, (_, ro) in enumerate(df_out_sorted.iterrows(), start=1):
                o_u = normalize_media_url(ro.get("영수증사진", ""))
                if o_u.startswith("http"):
                    html_ledger += f"<div class='receipt-box'><strong>[지출 No.{idx_o}] {esc(ro.get('날짜', ''))} - {esc(ro.get('내용', ''))} ({format_won(ro.get('지출액', 0))})</strong><br><small>{esc(ro.get('비고', ''))}</small><img src='{o_u}' alt='회비 영수증'></div>"
        html_ledger += "</div></body></html>"

        btn_d1, btn_d2 = st.columns(2, gap="small")
        btn_d1.download_button("📄 회비장부 인쇄/PDF 보고서 (HTML)", data=html_ledger.encode("utf-8"), file_name=f"{current_year}_교사회비사용내역_{datetime.date.today()}.html", mime="text/html", use_container_width=True)
        if btn_d2.button("🔄 회비 시트 날짜순 정리", use_container_width=True):
            try:
                with st.spinner("회비 시트를 날짜순으로 정렬 중..."):
                    sync_sheet_sorted_by_date(ws_in, min_cols=5)
                    sync_sheet_sorted_by_date(ws_out, min_cols=6)
                finish_and_return("✅ 회비 시트를 날짜순으로 정렬했습니다!", "dues_sub", "👀 전체 조회")
            except Exception as err:
                st.error(f"❌ 정렬 실패: {format_api_error(err)}")

    elif l_sub == "➕ 등록":
        reg_sub = render_sub_radio("dues_reg_sub", ["📥 입금 등록", "📤 지출 등록"])
        if reg_sub == "📥 입금 등록":
            if not df_in_sorted.empty:
                with st.expander("📋 기존 입금 내역 보기 (날짜순)", expanded=False):
                    st.dataframe(df_in_sorted[["날짜", "입금자명", "입금액", "비고"]].tail(5), use_container_width=True, hide_index=True)
            with st.form(f"new_in_{current_year}"):
                in_date = st.date_input("입금 일자", datetime.date.today()).strftime("%Y-%m-%d")
                in_name = st.text_input("입금자명")
                in_amount = st.number_input("입금액 (원)", min_value=0, step=1000)
                in_memo = st.text_input("비고")
                if st.form_submit_button("💾 추가 (날짜순 자동정렬)", type="primary", use_container_width=True):
                    if not in_name.strip() or in_amount == 0:
                        st.error("입금자명과 입금액을 입력해주세요.")
                    else:
                        try:
                            with st.spinner("저장 및 정렬 중..."):
                                gs_retry(ws_in.append_row, [len(df_in) + 1 if not df_in.empty else 1, in_date, in_name.strip(), format_won(in_amount), in_memo.strip()])
                                sync_sheet_sorted_by_date(ws_in, min_cols=5)
                            finish_and_return("✅ 입금 내역 등록 및 날짜순 정렬 완료!", "dues_sub", "👀 전체 조회")
                        except Exception as err:
                            st.error(f"❌ 등록 실패: {format_api_error(err)}")
        else:
            if not df_out_sorted.empty:
                with st.expander("📋 기존 지출 내역 보기 (날짜순)", expanded=False):
                    st.dataframe(df_out_sorted[["날짜", "내용", "지출액", "비고"]].tail(5), use_container_width=True, hide_index=True)

            out_add_key = f"new_out_{current_year}"
            staged_out_photo = photo_picker_stable("📎 영수증 사진 선택 (앨범/파일)", "회비 영수증 촬영", out_add_key, multiple=False)
            with st.form(f"new_out_form_{current_year}"):
                out_date = st.date_input("지출 일자", datetime.date.today()).strftime("%Y-%m-%d")
                out_detail = st.text_input("내용")
                out_amount = st.number_input("지출액 (원)", min_value=0, step=1000)
                out_memo = st.text_input("비고")
                if st.form_submit_button("💾 추가 (날짜순 자동정렬)", type="primary", use_container_width=True):
                    if not out_detail.strip() or out_amount == 0:
                        st.error("지출 내용과 금액을 입력해주세요.")
                    else:
                        try:
                            with st.spinner("저장 및 정렬 중..."):
                                p_url = upload_staged_media(staged_out_photo, f"회비지출_{out_detail}") if staged_out_photo else ""
                                gs_retry(ws_out.append_row, [len(df_out) + 1 if not df_out.empty else 1, out_date, out_detail.strip(), format_won(out_amount), out_memo.strip(), p_url])
                                sync_sheet_sorted_by_date(ws_out, min_cols=6)
                            finish_and_return("✅ 지출 내역 등록 및 날짜순 정렬 완료!", "dues_sub", "👀 전체 조회", reset_media_keys=out_add_key)
                        except Exception as err:
                            st.error(f"❌ 등록 실패: {format_api_error(err)}")

    elif l_sub == "📝 수정":
        e_type = st.radio("수정할 장부", ["입금 장부", "지출 장부"], horizontal=True)
        if e_type == "입금 장부" and not df_in_sorted.empty:
            opts = ["선택"] + df_in_sorted.apply(lambda r: f"[{safe_str(r.get('날짜', ''))}] {safe_str(r.get('입금자명', ''))} · {format_won(r.get('입금액', 0))}", axis=1).tolist()
            idx = st.selectbox("수정 내역 (날짜순)", range(len(opts)), format_func=lambda x: opts[x])
            if idx > 0:
                t = df_in_sorted.iloc[idx - 1]
                with st.form(f"edit_in_{current_year}_{t['sheet_row']}"):
                    e_d = st.date_input("날짜", parse_date_safe(t.get("날짜", ""))).strftime("%Y-%m-%d")
                    e_n = st.text_input("입금자명", value=safe_str(t.get("입금자명", "")))
                    e_a = st.number_input("입금액", value=parse_int_safe(t.get("입금액", 0)), step=1000)
                    e_m = st.text_input("비고", value=safe_str(t.get("비고", "")))
                    if st.form_submit_button("💾 저장 (날짜순 자동정렬)", type="primary", use_container_width=True):
                        try:
                            with st.spinner("수정 및 정렬 중..."):
                                r_idx = int(t["sheet_row"])
                                chunked_update(ws_in, [gspread.Cell(r_idx, 2, e_d), gspread.Cell(r_idx, 3, e_n.strip()), gspread.Cell(r_idx, 4, format_won(e_a)), gspread.Cell(r_idx, 5, e_m.strip())])
                                sync_sheet_sorted_by_date(ws_in, min_cols=5)
                            finish_and_return("✅ 입금 내역 수정 완료!", "dues_sub", "👀 전체 조회")
                        except Exception as err:
                            st.error(f"❌ 수정 실패: {format_api_error(err)}")
        elif e_type == "지출 장부" and not df_out_sorted.empty:
            opts = ["선택"] + df_out_sorted.apply(lambda r: f"[{safe_str(r.get('날짜', ''))}] {safe_str(r.get('내용', ''))} · {format_won(r.get('지출액', 0))}", axis=1).tolist()
            idx = st.selectbox("수정 내역 (날짜순)", range(len(opts)), format_func=lambda x: opts[x])
            if idx > 0:
                t = df_out_sorted.iloc[idx - 1]
                out_ed_key = f"ed_out_{current_year}_{t['sheet_row']}"
                staged_ed_out = photo_picker_stable("📎 영수증 사진 변경 (앨범/파일)", "회비 영수증 재촬영", out_ed_key, multiple=False)
                with st.form(f"edit_out_{current_year}_{t['sheet_row']}"):
                    e_d = st.date_input("날짜", parse_date_safe(t.get("날짜", ""))).strftime("%Y-%m-%d")
                    e_c = st.text_input("내용", value=safe_str(t.get("내용", "")))
                    e_a = st.number_input("지출액", value=parse_int_safe(t.get("지출액", 0)), step=1000)
                    e_m = st.text_input("비고", value=safe_str(t.get("비고", "")))
                    if st.form_submit_button("💾 저장 (날짜순 자동정렬)", type="primary", use_container_width=True):
                        try:
                            with st.spinner("수정 및 정렬 중..."):
                                p_url = safe_str(t.get("영수증사진", ""))
                                if staged_ed_out:
                                    up_p = upload_staged_media(staged_ed_out, f"회비지출_{e_c}")
                                    if up_p:
                                        p_url = up_p
                                r_idx = int(t["sheet_row"])
                                chunked_update(ws_out, [gspread.Cell(r_idx, 2, e_d), gspread.Cell(r_idx, 3, e_c.strip()), gspread.Cell(r_idx, 4, format_won(e_a)), gspread.Cell(r_idx, 5, e_m.strip()), gspread.Cell(r_idx, 6, p_url)])
                                sync_sheet_sorted_by_date(ws_out, min_cols=6)
                            finish_and_return("✅ 지출 내역 수정 완료!", "dues_sub", "👀 전체 조회", reset_media_keys=out_ed_key)
                        except Exception as err:
                            st.error(f"❌ 수정 실패: {format_api_error(err)}")

    elif l_sub == "🚨 삭제":
        d_type = st.radio("삭제 장부", ["입금 장부", "지출 장부"], horizontal=True)
        if d_type == "입금 장부" and not df_in_sorted.empty:
            opts = ["선택"] + df_in_sorted.apply(lambda r: f"[{safe_str(r.get('날짜', ''))}] {safe_str(r.get('입금자명', ''))} · {format_won(r.get('입금액', 0))}", axis=1).tolist()
            idx = st.selectbox("삭제 내역 (날짜순)", range(len(opts)), format_func=lambda x: opts[x])
            if st.button("🚨 삭제", type="primary", use_container_width=True) and idx > 0:
                try:
                    with st.spinner("삭제 및 재정렬 중..."):
                        gs_retry(ws_in.delete_rows, int(df_in_sorted.iloc[idx - 1]["sheet_row"]))
                        sync_sheet_sorted_by_date(ws_in, min_cols=5)
                    finish_and_return("✅ 입금 내역 삭제 완료!", "dues_sub", "👀 전체 조회")
                except Exception as err:
                    st.error(f"❌ 삭제 실패: {format_api_error(err)}")
        elif d_type == "지출 장부" and not df_out_sorted.empty:
            opts = ["선택"] + df_out_sorted.apply(lambda r: f"[{safe_str(r.get('날짜', ''))}] {safe_str(r.get('내용', ''))} · {format_won(r.get('지출액', 0))}", axis=1).tolist()
            idx = st.selectbox("삭제 내역 (날짜순)", range(len(opts)), format_func=lambda x: opts[x])
            if st.button("🚨 삭제", type="primary", use_container_width=True) and idx > 0:
                try:
                    with st.spinner("삭제 및 재정렬 중..."):
                        gs_retry(ws_out.delete_rows, int(df_out_sorted.iloc[idx - 1]["sheet_row"]))
                        sync_sheet_sorted_by_date(ws_out, min_cols=6)
                    finish_and_return("✅ 지출 내역 삭제 완료!", "dues_sub", "👀 전체 조회")
                except Exception as err:
                    st.error(f"❌ 삭제 실패: {format_api_error(err)}")
