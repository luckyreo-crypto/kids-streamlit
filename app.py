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
# 1. 전역 설정 및 연도/상태 초기화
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

DEFAULT_FONT_PX = 15.5


def calc_current_week_num(base_start_date: datetime.date) -> int:
    diff_days = (datetime.date.today() - base_start_date).days
    return max(1, min(52, (diff_days // 7) + 1))


# 저장 완료 후 조회 탭 이동 및 첨부파일 초기화 (위젯 생성 전 최상단 처리)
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
    ("base_font_size", DEFAULT_FONT_PX),
    ("pc_grid_cols", 5),
    ("authenticated", False),
    ("user_role_level", "guest"),
    ("privacy_mode", False),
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
        st.session_state["selected_bulletin_week"] = calc_current_week_num(
            YEAR_CONFIG[year_str]["start_date"]
        )
        st.session_state["last_sync_time"] = datetime.datetime.now().strftime("%H:%M:%S")
        st.cache_data.clear()


def render_year_switcher(prefix: str = ""):
    cur_y = st.session_state["selected_year"]
    c26, c27 = st.columns(2, gap="small")
    c26.button(
        "2026년",
        key=f"{prefix}_y26",
        use_container_width=True,
        type="primary" if cur_y == "2026" else "secondary",
        on_click=select_year_callback,
        args=("2026",),
    )
    c27.button(
        "2027년",
        key=f"{prefix}_y27",
        use_container_width=True,
        type="primary" if cur_y == "2027" else "secondary",
        on_click=select_year_callback,
        args=("2027",),
    )


def render_sub_radio(state_key: str, options: list) -> str:
    cur_val = st.session_state.get(state_key, options[0])
    if cur_val not in options:
        cur_val = options[0]
        st.session_state[state_key] = cur_val
    r_key = f"{state_key}_radio"
    if r_key not in st.session_state or st.session_state[r_key] not in options:
        st.session_state[r_key] = cur_val
    chosen = st.radio(
        "메뉴",
        options,
        horizontal=True,
        label_visibility="collapsed",
        key=r_key,
    )
    st.session_state[state_key] = chosen
    return chosen


current_year = st.session_state["selected_year"]
ACTIVE_SHEET_ID = YEAR_CONFIG[current_year]["sheet_id"]
start_date = YEAR_CONFIG[current_year]["start_date"]
font_px = float(st.session_state["base_font_size"])

# 우측 하단 슬림 '맨 위로' 플로팅 버튼
st.markdown(
    '<div id="top-anchor"></div><a href="#top-anchor" class="fab-button" aria-label="맨 위로">⬆</a>',
    unsafe_allow_html=True,
)

# 모바일 확대/축소 허용 + 실수로 뒤로가기 앱 이탈 방지
st.html(
    """
    <script>
    try {
        const parentDoc = window.parent.document;
        let metaViewport = parentDoc.querySelector('meta[name="viewport"]');
        if (!metaViewport) {
            metaViewport = parentDoc.createElement('meta');
            metaViewport.name = 'viewport';
            parentDoc.head.appendChild(metaViewport);
        }
        metaViewport.content = 'width=device-width, initial-scale=1.0, maximum-scale=5.0, user-scalable=yes';
        if (!window.parent.__ssBackGuard) {
            window.parent.__ssBackGuard = true;
            window.parent.history.pushState(null, "", window.parent.location.href);
            window.parent.addEventListener("popstate", function () {
                window.parent.history.pushState(null, "", window.parent.location.href);
            });
        }
    } catch (e) {}
    </script>
    """
)

# ==========================================
# 글로벌 CSS: 불필요 영역 제거 + 메뉴바 구분 + 반응형 카드/사진/배지
# ==========================================
st.markdown(
    f"""
    <style>
    /* 1. Streamlit Cloud 상단 헤더(GitHub/Share/Fork/툴바) 및 하단 배지 완전 숨김 */
    header[data-testid="stHeader"],
    div[data-testid="stToolbar"],
    div[data-testid="stDecoration"],
    div[data-testid="stStatusWidget"],
    div[data-testid="stAppDeployButton"],
    #MainMenu,
    footer,
    .stDeployButton,
    div[class*="viewerBadge"],
    div[class*="StatusWidget"],
    div[class*="profileContainer"],
    div[data-testid="manage-app-button"],
    button[kind="manageApp"],
    footer a,
    header a {{
        display: none !important;
        visibility: hidden !important;
        height: 0 !important;
        min-height: 0 !important;
        margin: 0 !important;
        padding: 0 !important;
    }}

    /* 좌측 사이드바 완전 숨김 */
    section[data-testid="stSidebar"],
    button[data-testid="collapsedControl"] {{
        display: none !important;
    }}

    /* 숨김 마커의 빈 세로 간격 제거 */
    div[data-testid="stElementContainer"]:has(.top-nav-marker),
    div[data-testid="stElementContainer"]:has(.class-group-box),
    div[data-testid="stElementContainer"]:has(.compact-member-card),
    div.element-container:has(.top-nav-marker),
    div.element-container:has(.class-group-box),
    div.element-container:has(.compact-member-card) {{
        display: none !important;
        height: 0 !important;
        margin: 0 !important;
        padding: 0 !important;
    }}

    section.main,
    div[data-testid="stAppViewContainer"] {{
        overflow-x: hidden !important;
    }}
    .block-container,
    div[data-testid="stAppViewBlockContainer"] {{
        padding: 0.35rem 0.6rem 4.2rem 0.6rem !important;
        max-width: 100% !important;
    }}

    html {{
        font-size: {font_px:.1f}px !important;
        scroll-behavior: smooth;
    }}
    body, p, div, span, label, li {{
        font-size: 1rem;
    }}

    button, input, select, textarea, div[data-testid="stToggle"] {{
        touch-action: manipulation !important;
    }}
    input[type="text"], input[type="password"], input[type="number"], textarea, div[data-baseweb="select"] {{
        min-height: 40px !important;
        border-radius: 9px !important;
        font-size: 0.94rem !important;
    }}
    button {{
        min-height: 36px !important;
        border-radius: 9px !important;
        font-weight: 700 !important;
    }}

    /* 2. 상단 구분형 메뉴바 */
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.top-nav-marker) {{
        background: linear-gradient(180deg, #eff6ff 0%, #f8fbff 100%) !important;
        border: 1.5px solid #bfdbfe !important;
        border-radius: 14px !important;
        padding: 8px 9px !important;
        margin-bottom: 10px !important;
        box-shadow: 0 2px 8px rgba(3, 102, 214, 0.06);
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.top-nav-marker) div[data-testid="stHorizontalBlock"] {{
        display: flex !important;
        flex-direction: row !important;
        flex-wrap: nowrap !important;
        gap: 5px !important;
        align-items: center !important;
        margin-bottom: 5px !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.top-nav-marker) div[data-testid="stHorizontalBlock"] > div[data-testid="column"],
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.top-nav-marker) div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"] {{
        flex: 1 1 0 !important;
        min-width: 0 !important;
        width: auto !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.top-nav-marker) button {{
        min-height: 35px !important;
        height: 35px !important;
        padding: 2px 4px !important;
        border-radius: 9px !important;
        line-height: 1.1 !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.top-nav-marker) button p {{
        font-size: 0.87rem !important;
        white-space: nowrap !important;
        letter-spacing: -0.3px !important;
        margin: 0 !important;
    }}
    .top-brand-bar {{
        display: flex;
        align-items: center;
        justify-content: space-between;
        margin-bottom: 6px;
        gap: 6px;
    }}
    .top-brand-title {{
        font-size: 1.04rem;
        font-weight: 800;
        color: #0b4ea2;
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
    }}
    .role-pill {{
        font-size: 0.74rem;
        font-weight: 800;
        padding: 2px 9px;
        border-radius: 999px;
        white-space: nowrap;
    }}
    .role-admin {{
        background: #dbeafe;
        color: #1d4ed8;
        border: 1px solid #93c5fd;
    }}
    .role-user {{
        background: #e2e8f0;
        color: #334155;
        border: 1px solid #cbd5e1;
    }}
    .nav-section-divider {{
        font-size: 0.74rem;
        font-weight: 800;
        color: #475569;
        border-top: 1px dashed #cbd5e1;
        margin: 5px 0 4px 0;
        padding-top: 4px;
        display: flex;
        align-items: center;
        gap: 4px;
    }}
    .nav-section-divider.admin-div {{
        color: #1d4ed8;
        border-top-color: #93c5fd;
    }}

    /* 3. 현황 요약 바 & 라디오 알약 */
    .summary-strip {{
        display: flex;
        flex-wrap: wrap;
        gap: 6px;
        background: #f8fafc;
        border: 1px solid #dce4ec;
        border-radius: 10px;
        padding: 6px 8px;
        margin-bottom: 8px;
        justify-content: space-between;
        align-items: center;
    }}
    .summary-chip {{
        flex: 1 1 auto;
        text-align: center;
        background: #ffffff;
        border: 1px solid #e2e8f0;
        border-radius: 8px;
        padding: 4px 6px;
        font-size: 0.84rem;
        line-height: 1.25;
        white-space: nowrap;
    }}
    .summary-chip b {{
        color: #0366d6;
        font-size: 0.95rem;
    }}
    .summary-chip.highlight b {{
        color: #d32f2f;
    }}
    div[role="radiogroup"] {{
        display: flex !important;
        flex-wrap: wrap !important;
        gap: 6px !important;
    }}
    div[role="radiogroup"] > label {{
        background: #f1f5f9;
        border: 1px solid #cbd5e1;
        border-radius: 999px;
        padding: 4px 11px !important;
        margin: 0 !important;
        min-height: 34px;
        display: flex;
        align-items: center;
    }}
    .class-header {{
        background-color: #f1f8ff;
        padding: 7px 11px;
        border-radius: 8px;
        color: #0366d6;
        font-weight: 800;
        font-size: 1.02rem;
        margin: 2px 0 6px 0;
        border-left: 4px solid #0366d6;
    }}

    /* 4. 개별 인원 & 출석 카드 (PC 4~5열 최적화 + 모바일 자동 1열) */
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) {{
        padding: 5px 6px !important;
        border-radius: 11px !important;
        margin-bottom: 5px !important;
        border: 1px solid #dce4ec !important;
        background-color: #ffffff !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.homeroom-card):not(:has(.class-group-box)) {{
        background-color: #eff6ff !important;
        border: 1.5px solid #93c5fd !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.assist-card):not(:has(.class-group-box)) {{
        background-color: #ecfdf5 !important;
        border: 1.5px solid #6ee7b7 !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)):hover {{
        background-color: #f8fbff !important;
        border-color: #0366d6 !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) > div > div[data-testid="stVerticalBlock"] {{
        gap: 0 !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) div[data-testid="stHorizontalBlock"] {{
        display: flex !important;
        flex-direction: row !important;
        flex-wrap: nowrap !important;
        align-items: center !important;
        gap: 6px !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) div[data-testid="stHorizontalBlock"] > div[data-testid="column"]:nth-child(1),
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"]:nth-child(1) {{
        flex: 0 0 auto !important;
        min-width: 58px !important;
        width: auto !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) div[data-testid="stHorizontalBlock"] > div[data-testid="column"]:nth-child(2),
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"]:nth-child(2) {{
        flex: 1 1 auto !important;
        min-width: 0 !important;
        width: auto !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) div[data-testid="stHorizontalBlock"] > div[data-testid="column"]:nth-child(3),
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"]:nth-child(3) {{
        flex: 0 0 38px !important;
        min-width: 38px !important;
        width: 38px !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) div[data-testid="stButton"] {{
        width: 36px !important;
        display: flex !important;
        justify-content: center !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) button {{
        width: 36px !important;
        min-width: 36px !important;
        height: 36px !important;
        min-height: 36px !important;
        padding: 0 !important;
        display: flex !important;
        align-items: center !important;
        justify-content: center !important;
        overflow: visible !important;
        border-radius: 9px !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) button p {{
        margin: 0 !important;
        padding: 0 !important;
        font-size: 1.05rem !important;
        line-height: 1 !important;
        white-space: nowrap !important;
    }}

    /* 사각 프로필 사진 + 배지 */
    .member-photo-col {{
        display: flex;
        flex-direction: column;
        align-items: center;
        justify-content: center;
        gap: 3px;
    }}
    .simple-avatar {{
        width: 54px !important;
        height: 54px !important;
        min-width: 54px !important;
        min-height: 54px !important;
        border-radius: 9px !important;
        object-fit: cover !important;
        object-position: center 20% !important;
        display: block;
        flex-shrink: 0;
        border: 1px solid #e2e8f0;
        background-color: #f8fafc;
    }}
    .simple-avatar-icon {{
        width: 54px !important;
        height: 54px !important;
        min-width: 54px !important;
        min-height: 54px !important;
        border-radius: 9px !important;
        background-color: #eef6ff;
        border: 1px solid #dbeafe;
        display: flex;
        align-items: center;
        justify-content: center;
        font-size: 26px;
        flex-shrink: 0;
    }}
    .photo-under-badge {{
        display: inline-block;
        font-size: 0.7rem;
        font-weight: 800;
        color: #b91c1c;
        background-color: #fee2e2;
        border: 1px solid #fca5a5;
        border-radius: 5px;
        padding: 1px 5px;
        text-align: center;
        line-height: 1.2;
        white-space: nowrap !important;
        word-break: keep-all !important;
        width: max-content;
        min-width: 54px;
        box-sizing: border-box;
    }}
    .member-name-line {{
        display: flex;
        align-items: center;
        min-height: 54px;
        font-size: 0.98rem;
        line-height: 1.25;
        gap: 4px;
        flex-wrap: wrap;
        padding-left: 1px;
    }}
    .badge-hr {{
        font-size: 0.72rem;
        font-weight: 800;
        background: #0366d6;
        color: #ffffff;
        padding: 1px 6px;
        border-radius: 999px;
        white-space: nowrap;
    }}
    .badge-sub {{
        font-size: 0.72rem;
        font-weight: 800;
        background: #059669;
        color: #ffffff;
        padding: 1px 6px;
        border-radius: 999px;
        white-space: nowrap;
    }}
    .badge-pos {{
        font-size: 0.72rem;
        font-weight: 800;
        background: #fef3c7;
        color: #b45309;
        border: 1px solid #fcd34d;
        padding: 1px 6px;
        border-radius: 999px;
        white-space: nowrap;
    }}
    .badge-cls {{
        font-size: 0.72rem;
        font-weight: 800;
        background: #dbeafe;
        color: #1d4ed8;
        border: 1px solid #93c5fd;
        padding: 1px 6px;
        border-radius: 999px;
        white-space: nowrap;
    }}
    .badge-cls-sub {{
        font-size: 0.72rem;
        font-weight: 800;
        background: #d1fae5;
        color: #047857;
        border: 1px solid #6ee7b7;
        padding: 1px 6px;
        border-radius: 999px;
        white-space: nowrap;
    }}

    div[data-testid="stVerticalBlockBorderWrapper"]:has(.attendance-card):not(:has(.class-group-box)) div[data-testid="stToggle"] {{
        padding: 0 !important;
        margin: 0 !important;
        min-height: 54px !important;
        display: flex;
        align-items: center;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.attendance-card):not(:has(.class-group-box)) div[data-testid="stToggle"] label p {{
        font-size: 0.96rem !important;
        font-weight: 800 !important;
        color: #111 !important;
    }}

    /* 5. 행사 사진 균일 격자 & 동영상 */
    .event-photo-grid {{
        display: grid;
        grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
        gap: 8px;
        width: 100%;
        margin-top: 8px;
    }}
    .event-photo-tile {{
        display: block;
        width: 100%;
        aspect-ratio: 4 / 3;
        overflow: hidden;
        border-radius: 8px;
        border: 1px solid #e2e8f0;
        background: #f8fafc;
    }}
    .event-photo-tile img {{
        width: 100%;
        height: 100%;
        object-fit: cover;
        display: block;
    }}
    .media-thumb {{
        width: 100%;
        max-height: 260px;
        object-fit: contain;
        border-radius: 8px;
        background: #f8fafc;
        border: 1px solid #e2e8f0;
    }}
    .video-box {{
        width: 100%;
        background: #000000;
        border-radius: 10px;
        overflow: hidden;
        margin: 8px 0;
    }}
    .video-box iframe,
    .video-box video {{
        width: 100%;
        height: 260px;
        max-height: 55vh;
        object-fit: contain;
        border: none;
        display: block;
    }}
    .staged-box {{
        background: #ecfdf5;
        border: 1px solid #86efac;
        border-radius: 9px;
        padding: 6px 10px;
        font-size: 0.84rem;
        color: #166534;
        font-weight: 700;
        margin: 4px 0 8px 0;
    }}
    .fab-button {{
        position: fixed;
        bottom: 14px;
        right: 12px;
        width: 40px;
        height: 40px;
        display: flex;
        align-items: center;
        justify-content: center;
        background-color: rgba(3, 102, 214, 0.86);
        color: #ffffff !important;
        border-radius: 50%;
        text-decoration: none;
        font-weight: 800;
        font-size: 1.05rem;
        box-shadow: 0 3px 10px rgba(0, 0, 0, 0.22);
        z-index: 999999;
    }}

    /* 6. 모바일 전용 반응형 미세 조정 (<= 768px) */
    @media (max-width: 768px) {{
        html {{
            font-size: {max(13.0, font_px - 0.8):.1f}px !important;
        }}
        .block-container,
        div[data-testid="stAppViewBlockContainer"] {{
            padding: 0.3rem 0.4rem 4.2rem 0.4rem !important;
        }}
        div[data-testid="stVerticalBlockBorderWrapper"]:has(.top-nav-marker) {{
            padding: 6px 6px !important;
        }}
        div[data-testid="stVerticalBlockBorderWrapper"]:has(.top-nav-marker) button {{
            min-height: 34px !important;
            height: 34px !important;
            padding: 1px 2px !important;
        }}
        div[data-testid="stVerticalBlockBorderWrapper"]:has(.top-nav-marker) button p {{
            font-size: 0.82rem !important;
            letter-spacing: -0.5px !important;
        }}
        .simple-avatar,
        .simple-avatar-icon {{
            width: 62px !important;
            height: 62px !important;
            min-width: 62px !important;
            min-height: 62px !important;
        }}
        .member-name-line {{
            min-height: 62px;
            font-size: 1.04rem;
        }}
        div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) div[data-testid="stHorizontalBlock"] > div[data-testid="column"]:nth-child(1),
        div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"]:nth-child(1) {{
            min-width: 66px !important;
        }}
        div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):not(:has(.class-group-box)) button {{
            width: 42px !important;
            min-width: 42px !important;
            height: 42px !important;
            min-height: 42px !important;
        }}
        .event-photo-grid {{
            grid-template-columns: repeat(2, 1fr);
            gap: 6px;
        }}
        div[role="dialog"] > div {{
            padding: 0.85rem !important;
            max-width: 96vw !important;
        }}
    }}

    .top-nav-marker,
    .class-group-box,
    .compact-member-card,
    .attendance-card,
    .homeroom-card,
    .assist-card {{
        display: none;
    }}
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
            st.markdown(
                f"<h2 style='text-align:center; color:#0366d6; margin-bottom:6px;'>🌱 {current_year} 슈팅스타 통합관리</h2>",
                unsafe_allow_html=True,
            )
            st.markdown(
                "<p style='text-align:center; color:#555; margin-bottom:6px;'>접속할 연도를 선택하세요</p>",
                unsafe_allow_html=True,
            )
            render_year_switcher("login")
            st.markdown(
                "<p style='text-align:center; color:gray; margin-top:12px;'>관리자 또는 일반사용자 비밀번호를 입력해주세요.</p>",
                unsafe_allow_html=True,
            )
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
# 3. 공통 유틸리티, API 재시도, 담임·보조·직책 로직, 안정형 사진 첨부
# ==========================================
def switch_menu_callback(menu_name, class_filter=None):
    if menu_name in FINANCE_MENUS and not is_admin_user:
        menu_name = "🏫 반"
    st.session_state["current_menu"] = menu_name
    if class_filter is not None:
        st.session_state["att_focus_class"] = class_filter


def safe_str(val) -> str:
    if pd.isna(val) or str(val).strip() in ["None", "nan", "NaT", ""]:
        return ""
    return str(val).strip()


def esc(val) -> str:
    return html.escape(safe_str(val))


def format_api_error(err: Exception) -> str:
    status = getattr(getattr(err, "response", None), "status_code", None)
    if status == 429:
        return "구글 시트 요청이 잠시 몰렸습니다(429). 10초 뒤 다시 시도해 주세요."
    if status == 403:
        return "구글 시트 편집 권한이 없습니다(403). 시트 [공유]에서 서비스 계정 이메일을 '편집자'로 등록해 주세요."
    if status == 404:
        return "구글 시트를 찾을 수 없습니다(404). Secrets의 시트 ID를 확인해 주세요."
    if status == 400:
        return "구글 시트 범위/형식 오류(400)가 발생했습니다. [🔄 동기화] 후 다시 시도해 주세요."
    return f"구글 시트 통신 오류({status or type(err).__name__}). 잠시 후 다시 시도해 주세요."


def gs_retry(fn, *args, retries: int = 4, base_delay: float = 1.2, **kwargs):
    """구글 시트 API 일시 오류(429/5xx/401) 자동 재시도"""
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
            vals = [str(h).strip() for h in gs_retry(ws_target.row_values, 1)]
            if vals:
                return vals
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


def chunked_update(worksheet, cells, chunk_size: int = 150):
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
        h_cells = [gspread.Cell(1, start_c + i, mc) for i, mc in enumerate(missing)]
        chunked_update(ws_target, h_cells)
        actual_headers.extend(missing)
    return actual_headers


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
    m1 = get_memo1(row)
    m2 = get_memo2(row)
    if m1 and m2:
        return f"{m1} | [특이사항] {m2}"
    if m2:
        return f"[특이사항] {m2}"
    return m1


def parse_int_safe(val) -> int:
    if pd.isna(val) or str(val).strip() == "":
        return 0
    cleaned = re.sub(r"[^0-9.-]", "", str(val))
    if not cleaned or cleaned in ("-", ".", "-."):
        return 0
    try:
        return int(float(cleaned))
    except Exception:
        return 0


def format_won(val) -> str:
    return f"{parse_int_safe(val):,}원"


def parse_date_safe(date_str) -> datetime.date:
    """두 자리 연도(35~99 -> 19xx, 00~34 -> 20xx) 및 6/8자리 숫자 날짜까지 안전 파싱"""
    s = safe_str(date_str)
    if not s:
        return datetime.date.today()
    try:
        clean_str = s.replace(" ", "").rstrip(".").replace(".", "-").replace("/", "-")[:10]
        if len(clean_str) == 6 and clean_str.isdigit():
            yy = int(clean_str[:2])
            clean_str = ("19" if yy >= 35 else "20") + clean_str
        elif len(clean_str) == 8 and clean_str.count("-") == 2 and len(clean_str.split("-")[0]) == 2:
            yy = int(clean_str.split("-")[0])
            clean_str = ("19" if yy >= 35 else "20") + clean_str
        if len(clean_str) == 8 and "-" not in clean_str:
            return datetime.datetime.strptime(clean_str, "%Y%m%d").date()
        return datetime.datetime.strptime(clean_str, "%Y-%m-%d").date()
    except Exception:
        return datetime.date.today()


def clamp_birth_date(
    d: datetime.date,
    min_d: datetime.date = datetime.date(1920, 1, 1),
    max_d: datetime.date = None,
) -> datetime.date:
    """date_input의 min_value/max_value 초과·미만 오류(StreamlitValueAboveMaxError) 원천 차단"""
    max_d = max_d or datetime.date.today()
    return min(max(d, min_d), max_d)


def parse_date_for_sort(date_str) -> datetime.date:
    s = safe_str(date_str)
    if not s:
        return datetime.date(9999, 12, 31)
    try:
        clean_str = s.replace(" ", "").rstrip(".").replace(".", "-").replace("/", "-")[:10]
        if len(clean_str) == 6 and clean_str.isdigit():
            yy = int(clean_str[:2])
            clean_str = ("19" if yy >= 35 else "20") + clean_str
        elif len(clean_str) == 8 and clean_str.count("-") == 2 and len(clean_str.split("-")[0]) == 2:
            yy = int(clean_str.split("-")[0])
            clean_str = ("19" if yy >= 35 else "20") + clean_str
        if len(clean_str) == 8 and "-" not in clean_str:
            return datetime.datetime.strptime(clean_str, "%Y%m%d").date()
        return datetime.datetime.strptime(clean_str, "%Y-%m-%d").date()
    except Exception:
        return datetime.date(9999, 12, 31)


def parse_birth_month_day(date_str):
    s = safe_str(date_str)
    if not s:
        return None
    try:
        clean_str = s.replace(" ", "").rstrip(".").replace(".", "-").replace("/", "-")[:10]
        if len(clean_str) == 6 and clean_str.isdigit():
            m, d = int(clean_str[2:4]), int(clean_str[4:6])
        elif len(clean_str) == 8 and clean_str.isdigit():
            m, d = int(clean_str[4:6]), int(clean_str[6:8])
        elif "-" in clean_str and len(clean_str.split("-")) == 3:
            parts = clean_str.split("-")
            m, d = int(parts[1]), int(parts[2])
        else:
            return None
        if 1 <= m <= 12 and 1 <= d <= 31:
            return (m, d)
    except Exception:
        pass
    return None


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
    if g in ("선생님", "교사"):
        return "선생님"
    if g in ("학생", "새친구", "일반") or is_inactive_row(row):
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
    if g in ("비활성", "타교회"):
        return get_memo2(row) or get_memo1(row) or g
    return g


def is_new_friend_row(row) -> bool:
    return (get_gubun_value(row) == "새친구") or ("새친구" in get_combined_memo(row))


def get_role(row) -> str:
    lbl = normalize_role_label(row)
    if lbl in ("목사님", "교역자"):
        return "pastor"
    if lbl in ("전도사님", "선생님", "교사"):
        return "teacher"
    return "student"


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
    if any(k in c_str for k in ["교역자", "전도사", "목사"]):
        pri = 3
    elif any(k in c_str for k in ["선생님", "교사", "임원"]):
        pri = 2
    else:
        pri = 1
    return (pri, natural_sort_key(c_str))


def extract_staff_position(row) -> str:
    """직책 추출: 1순위 '직책' 컬럼, 2순위 이름/비고의 부장·부감·총무·회계·서기·찬양·미디어"""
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
        if code:
            return (code, "보조" if is_sub else "담임")
        return ("", "")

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
    if m2:
        return (int(m2.group(1)), 0)
    return (90, 90)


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
    for kw, rk in [
        ("목사", 5), ("전도사", 10),
        ("부장", 20), ("부감", 30), ("총무", 40), ("회계", 50), ("서기", 55),
    ]:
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
    matched["_s"] = matched.apply(
        lambda r: (0 if r["assigned_role"] != "보조" else 1, get_teacher_sort_tuple(r)),
        axis=1,
    )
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
                parts.append(
                    nm if any(k in nm for k in ["선생님", "교사", "목사", "전도사"]) else f"{nm} 선생님"
                )
        if parts:
            return f"{code} ({' · '.join(parts)})"
    return c_str


def is_enrolled_at_date(row, target_date) -> bool:
    reg_str = safe_str(row.get("등록일", ""))
    if reg_str and parse_date_safe(reg_str) > target_date:
        return False
    if is_inactive_row(row):
        ch = safe_str(row.get("변동일", ""))
        return parse_date_safe(ch) > target_date if ch else False
    return True


def get_date_from_week_str(w_str) -> datetime.date:
    w_str = str(w_str).strip()
    if w_str.endswith("주"):
        try:
            return start_date + datetime.timedelta(days=(int(w_str.replace("주", "")) - 1) * 7)
        except Exception:
            pass
    return parse_date_safe(w_str)


def format_week_display(w_str) -> str:
    w_str = str(w_str).strip()
    if w_str.endswith("주"):
        return f"{w_str} ({get_date_from_week_str(w_str).strftime('%m/%d')})"
    return w_str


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
    cam_key = f"_camtog_{key_prefix}"

    uploaded = st.file_uploader(
        upload_label,
        type=None,
        accept_multiple_files=multiple,
        key=f"up_{key_prefix}_v{ver}",
        help="핸드폰 앨범의 사진(JPG/PNG/HEIC 등)을 선택하면 즉시 첨부됩니다.",
    )
    use_cam = st.toggle(f"📷 {camera_label}", value=False, key=cam_key)
    cam_file = st.camera_input(camera_label, key=f"cam_{key_prefix}_v{ver}") if use_cam else None

    if multiple:
        staged = list(st.session_state.get(stage_key, []))
        sigs = {(x["name"], len(x["data"])) for x in staged}
        incoming = list(uploaded) if uploaded else []
        if cam_file is not None:
            incoming.append(cam_file)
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
            pv = ", ".join([x["name"] for x in staged[:3]]) + (
                f" 외 {len(staged) - 3}건" if len(staged) > 3 else ""
            )
            c1.markdown(
                f"<div class='staged-box'>✅ 첨부 완료 ({len(staged)}개): {esc(pv)}</div>",
                unsafe_allow_html=True,
            )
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
        kb = max(1, len(item["data"]) // 1024)
        c1.markdown(
            f"<div class='staged-box'>✅ 첨부 완료: {esc(item['name'])} ({kb:,}KB)</div>",
            unsafe_allow_html=True,
        )
        if c2.button("🗑️ 취소", key=f"clr_{key_prefix}_v{ver}", use_container_width=True):
            st.session_state["_pending_media_reset"] = [key_prefix]
            st.rerun()
    return item


def upload_staged_media(media_item, label_name: str) -> str:
    """세션에 보관된 미디어 dict(name, type, data)를 프록시로 안전하게 업로드"""
    if not media_item or not isinstance(media_item, dict):
        return ""
    raw_bytes = media_item.get("data")
    if not raw_bytes or len(raw_bytes) < 16:
        return ""

    img = None
    buf = None
    file_data = raw_bytes
    b64 = None
    payload = None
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
                file_data = buf.getvalue()
                mime = "image/jpeg"
                final_fn = final_fn.rsplit(".", 1)[0] + ".jpg"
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
                img = None
                buf = None

        b64 = base64.b64encode(file_data).decode("utf-8")
        file_data = None
        payload = {"fileName": final_fn, "mimeType": mime, "base64Data": b64}
        b64 = None

        proxy_key = get_secret_safe("PROXY_AUTH_KEY", "")
        auth_h = {"Authorization": f"Bearer {proxy_key}"} if proxy_key else {}
        res_url = ""
        last_err = ""

        for attempt in range(3):
            try:
                headers_req = auth_h if (attempt == 0 and auth_h) else {}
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
            except Exception as ex:
                last_err = str(ex)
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


def upload_raw_file(file_obj, label_name: str) -> str:
    """개별 슬롯 file_uploader에서 받은 파일을 바로 업로드"""
    if file_obj is None:
        return ""
    try:
        raw_b = file_obj.getvalue()
        if not raw_b or len(raw_b) < 16:
            return ""
        item = {
            "name": safe_str(getattr(file_obj, "name", "")) or "photo.jpg",
            "type": safe_str(getattr(file_obj, "type", "")) or "image/jpeg",
            "data": raw_b,
        }
        return upload_staged_media(item, label_name)
    except Exception:
        return ""


def sync_sheet_sorted_by_date(ws_target, min_cols: int = 5, date_col_name: str = "날짜", num_col_name: str = "번호"):
    """구글 시트를 날짜 오름차순으로 정렬하고 번호(1, 2, 3...) 자동 재부여"""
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
        sheet_r = ni + 1
        for ci, v in enumerate(rv, start=1):
            cells.append(gspread.Cell(sheet_r, ci, str(v)))

    orig_data_len = len(all_vals) - 1
    if orig_data_len > len(rows):
        for clear_r in range(len(rows) + 2, orig_data_len + 2):
            for ci in range(1, col_cnt + 1):
                cells.append(gspread.Cell(clear_r, ci, ""))

    if cells:
        chunked_update(ws_target, cells)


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
    """A4(210mm) 고정 HTML 보고서: 1월→12월 순, 행사 1건당 1페이지, 사진 개수별 자동 맞춤"""
    parts = [
        "<!DOCTYPE html><html lang='ko'><head><meta charset='utf-8'>",
        f"<title>{esc(doc_title)}</title><style>",
        "@page { size: A4 portrait; margin: 12mm; }",
        "* { box-sizing: border-box; }",
        "body { font-family: 'Malgun Gothic','Apple SD Gothic Neo',sans-serif; color: #1e293b; margin: 0; padding: 16px 10px 40px 10px; background: #e2e8f0; }",
        ".toolbar { max-width: 210mm; margin: 0 auto 12px auto; display: flex; justify-content: space-between; align-items: center; gap: 8px; }",
        ".toolbar-hint { font-size: 12px; color: #334155; }",
        ".print-btn { background: #0366d6; color: #fff; border: none; padding: 9px 18px; border-radius: 7px; font-weight: 700; cursor: pointer; font-size: 13px; }",
        ".a4-page { width: 210mm; max-width: 100%; min-height: 280mm; margin: 0 auto 18px auto; padding: 14mm 13mm; background: #ffffff; border-radius: 6px; box-shadow: 0 4px 14px rgba(15,23,42,0.12); page-break-after: always; break-after: page; }",
        ".a4-page:last-child { page-break-after: auto; break-after: auto; margin-bottom: 0; }",
        "h1 { text-align: center; color: #0366d6; font-size: 19px; margin: 0 0 14px 0; padding-bottom: 8px; border-bottom: 2px solid #0366d6; }",
        "table.summary-tbl { width: 100%; border-collapse: collapse; table-layout: fixed; }",
        "table.summary-tbl th, table.summary-tbl td { border: 1px solid #cbd5e1; padding: 6px 7px; vertical-align: middle; line-height: 1.35; }",
        "table.summary-tbl th { background: #eff6ff; color: #1e3a8a; font-size: 12px; text-align: center; }",
        "td.c-no { width: 7%; text-align: center; font-size: 11px; color: #64748b; }",
        "td.c-date { width: 17%; text-align: center; white-space: nowrap; font-size: 11px; color: #334155; }",
        "td.c-title { width: 28%; font-size: 11.5px; font-weight: 700; word-break: keep-all; overflow-wrap: break-word; }",
        "td.c-desc { width: 48%; font-size: 11px; word-break: break-word; color: #334155; }",
        "tr { break-inside: avoid; page-break-inside: avoid; }",
        ".ev-header { display: flex; justify-content: space-between; align-items: baseline; gap: 10px; background: #f1f8ff; border-left: 5px solid #0366d6; padding: 9px 12px; border-radius: 6px; margin-bottom: 10px; }",
        ".ev-title { font-size: 16px; font-weight: 800; color: #0b4ea2; word-break: keep-all; }",
        ".ev-date { font-size: 12px; font-weight: 700; color: #475569; white-space: nowrap; }",
        ".ev-body { font-size: 12.5px; line-height: 1.55; margin: 0 2px 8px 2px; white-space: pre-wrap; word-break: break-word; }",
        ".ev-notice { font-size: 11.5px; color: #b91c1c; background: #fef2f2; border: 1px solid #fecaca; padding: 6px 9px; border-radius: 5px; margin-bottom: 10px; }",
        ".photo-grid { display: grid; gap: 8px; margin-top: 10px; width: 100%; }",
        ".cnt-1 { grid-template-columns: 1fr; max-width: 420px; margin: 10px auto 0 auto; }",
        ".cnt-2 { grid-template-columns: repeat(2, 1fr); }",
        ".cnt-3 { grid-template-columns: repeat(3, 1fr); }",
        ".photo-card { break-inside: avoid; page-break-inside: avoid; border: 1px solid #e2e8f0; border-radius: 6px; overflow: hidden; background: #f8fafc; display: flex; align-items: center; justify-content: center; padding: 2px; }",
        ".cnt-1 .photo-card { height: 270px; }",
        ".cnt-2 .photo-card { height: 185px; }",
        ".cnt-3 .photo-card { height: 145px; }",
        ".compact .photo-card { height: 115px; }",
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
            "<table class='summary-tbl'><thead><tr>"
            "<th style='width:7%;'>번호</th><th style='width:17%;'>날짜</th>"
            "<th style='width:28%;'>행사명</th><th style='width:48%;'>세부내용</th>"
            "</tr></thead><tbody>"
        )
        for idx_s, (_, r_e) in enumerate(rows_df.iterrows(), start=1):
            d_txt = safe_str(r_e.get("세부내용", ""))
            d_short = d_txt[:95] + ("..." if len(d_txt) > 95 else "")
            parts.append(
                f"<tr><td class='c-no'>{idx_s}</td>"
                f"<td class='c-date'>{esc(r_e.get('날짜', ''))}</td>"
                f"<td class='c-title'>{esc(r_e.get('활동명', ''))}</td>"
                f"<td class='c-desc'>{esc(d_short)}</td></tr>"
            )
        parts.append("</tbody></table></div>")

    total_ev = len(rows_df)
    for idx_ev, (_, r_e) in enumerate(rows_df.iterrows(), start=1):
        urls = [get_photo_fn(r_e, i) for i in range(1, 16) if get_photo_fn(r_e, i).startswith("http")]
        imgs = [normalize_media_url(u) for u in urls if not is_video_url(u)]
        vids = [normalize_media_url(u) for u in urls if is_video_url(u)]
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
        if imgs:
            n_img = len(imgs)
            if n_img == 1:
                g_cls = "photo-grid cnt-1"
            elif n_img <= 4:
                g_cls = "photo-grid cnt-2"
            elif n_img <= 9:
                g_cls = "photo-grid cnt-3"
            else:
                g_cls = "photo-grid cnt-3 compact"
            parts.append(
                f"<div class='{g_cls}'>"
                + "".join([f"<div class='photo-card'><img src='{u}' alt='행사 사진'></div>" for u in imgs])
                + "</div>"
            )
        if vids:
            vid_links = " | ".join([f"<a href='{u}' target='_blank'>동영상 {i}</a>" for i, u in enumerate(vids, start=1)])
            parts.append(f"<div class='vid-note'>🎬 첨부 동영상: {vid_links}</div>")
        parts.append("</div>")

    parts.append("</body></html>")
    return "".join(parts)


# ==========================================
# 4. 구글 시트 연동 (batchGet 1회 일괄 조회)
# ==========================================
@st.cache_resource
def init_connection():
    scopes = ["https://www.googleapis.com/auth/spreadsheets", "https://www.googleapis.com/auth/drive"]
    creds = Credentials.from_service_account_info(st.secrets["gcp_service_account"], scopes=scopes)
    return gspread.authorize(creds)


@st.cache_resource
def get_worksheets_for_sheet(sheet_id: str):
    sh = gs_retry(init_connection().open_by_key, sheet_id)
    existing_map = {w.title: w for w in gs_retry(sh.worksheets)}

    def safe_get_or_create(title, rows, cols, hdrs):
        if title in existing_map:
            return existing_map[title]
        ws_new = gs_retry(sh.add_worksheet, title, rows, cols)
        if hdrs:
            gs_retry(ws_new.append_row, hdrs)
        return ws_new

    ws_m = safe_get_or_create("교적부", 300, 70, ROSTER_2027_HEADERS)
    ws_a = safe_get_or_create(
        "활동간식", 500, 20, ["날짜", "활동명", "세부내용", "공지사항"] + [f"사진{i}" for i in range(1, 16)] + ["등록일"]
    )
    ws_s = safe_get_or_create(
        "주차별통계",
        200,
        15,
        ["주차", "행사명", "유년부 재적", "유년부 출석", "추가", "유년부 합계", "교사재적", "교사출석", "총합", "비고", "업데이트일시"],
    )
    ws_r = safe_get_or_create("영수증", 500, 10, ["번호", "날짜", "구매처", "내용", "비용", "비고", "영수증사진"])
    ws_in = safe_get_or_create("회비입금", 500, 10, ["번호", "날짜", "입금자명", "입금액", "비고"])
    ws_out = safe_get_or_create("회비지출", 500, 10, ["번호", "날짜", "내용", "지출액", "비고", "영수증사진"])
    ws_p = safe_get_or_create("기도순서", 500, 5, ["번호", "날짜", "이름", "비고"])
    ws_b = safe_get_or_create("주보관리", 60, 10, ["주차", "날짜", "주보이미지1", "주보이미지2", "비고", "업데이트일시"])
    return sh, ws_m, ws_a, ws_s, ws_r, ws_in, ws_out, ws_p, ws_b


@st.cache_data(ttl=180, max_entries=4)
def fetch_sheet_values_by_id(sheet_id: str):
    """8개 시트를 values_batch_get 단 1회 요청으로 조회해 API 429 차단"""
    sh, *ws_list = get_worksheets_for_sheet(sheet_id)
    ranges = [f"'{w.title}'" for w in ws_list]
    try:
        resp = gs_retry(sh.values_batch_get, ranges)
        v_ranges = resp.get("valueRanges", [])
        if len(v_ranges) == len(ws_list):
            return [vr.get("values", []) for vr in v_ranges]
    except Exception:
        pass
    return [gs_retry(w.get_all_values) for w in ws_list]


@st.cache_data(ttl=600, max_entries=2)
def build_legacy_photo_lookup(current_sheet_id: str) -> dict:
    photo_map = {}
    seen_ids = set()
    for sid in [YEAR_CONFIG["2026"]["sheet_id"], current_sheet_id]:
        if not sid or sid in seen_ids:
            continue
        seen_ids.add(sid)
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
            pi = hr.index("사진")
            ni = hr.index("이름")
            ii = hr.index("학생ID") if "학생ID" in hr else -1
            for rv in m_vals[1:]:
                if len(rv) <= max(pi, ni):
                    continue
                pu = safe_str(rv[pi])
                nm = safe_str(rv[ni])
                if not pu.startswith("http") or not nm:
                    continue
                photo_map.setdefault(f"name:{clean_person_name_for_match(nm)}", pu)
                photo_map.setdefault(f"raw:{nm}", pu)
                if ii >= 0 and len(rv) > ii and safe_str(rv[ii]):
                    photo_map.setdefault(f"id:{safe_str(rv[ii])}", pu)
        except Exception:
            continue
    return photo_map


def match_existing_photo(row, plookup: dict) -> str:
    cur = safe_str(row.get("사진", ""))
    if cur.startswith("http"):
        return cur
    sid = safe_str(row.get("학생ID", ""))
    nm = safe_str(row.get("이름", ""))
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
        "비고1": safe_str(fields.get("비고1", "")),
        "비고": safe_str(fields.get("비고1", "")),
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
                max_len = len(cols)
                norm_rows = [list(r)[:max_len] + [""] * max(0, max_len - len(r)) for r in vals[1:]]
                df_t = pd.DataFrame(norm_rows, columns=cols)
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


(
    ws, df, headers,
    ws_act, df_act, ws_stat, df_stat,
    ws_r, df_r, ws_in, df_in,
    ws_out, df_out, ws_p, df_p,
    ws_b, df_b,
) = get_all_data(current_year)

# ==========================================
# 5. 구분된 상단 메뉴바 (주요 메뉴 3×3 + 관리자 재정 2열)
# ==========================================
allowed_menus = COMMON_MENUS + (FINANCE_MENU_LIST if is_admin_user else [])
if st.session_state["current_menu"] not in allowed_menus:
    st.session_state["current_menu"] = "🏫 반"

with st.container(border=True):
    st.markdown('<div class="top-nav-marker"></div>', unsafe_allow_html=True)
    role_badge_txt = "관리자 모드" if is_admin_user else "일반 사용자"
    role_cls = "role-admin" if is_admin_user else "role-user"
    st.markdown(
        f"<div class='top-brand-bar'>"
        f"<div class='top-brand-title'>🌱 {current_year} 슈팅스타 유년부</div>"
        f"<span class='role-pill {role_cls}'>{role_badge_txt}</span>"
        f"</div>",
        unsafe_allow_html=True,
    )

    cur_y = st.session_state["selected_year"]
    ctrl = st.columns([1.0, 1.0, 1.25, 0.85, 0.85], gap="small")
    ctrl[0].button(
        "26년",
        key="top_y26",
        use_container_width=True,
        type="primary" if cur_y == "2026" else "secondary",
        on_click=select_year_callback,
        args=("2026",),
    )
    ctrl[1].button(
        "27년",
        key="top_y27",
        use_container_width=True,
        type="primary" if cur_y == "2027" else "secondary",
        on_click=select_year_callback,
        args=("2027",),
    )
    if ctrl[2].button("🔄 동기화", help="구글 시트 변경사항 즉시 반영", use_container_width=True, key="top_sync"):
        force_refresh_data()
    if ctrl[3].button("A-", help="글자 작게", use_container_width=True, key="top_fm"):
        st.session_state["base_font_size"] = max(13.0, round(font_px - 1.0, 1))
        st.rerun()
    if ctrl[4].button("A+", help="글자 크게", use_container_width=True, key="top_fp"):
        st.session_state["base_font_size"] = min(23.0, round(font_px + 1.0, 1))
        st.rerun()

    st.markdown('<div class="nav-section-divider">📌 주요 메뉴</div>', unsafe_allow_html=True)
    for rs in range(0, len(COMMON_MENUS), 3):
        row_items = COMMON_MENUS[rs : rs + 3]
        m_cols = st.columns(len(row_items), gap="small")
        for ic, mn in enumerate(row_items):
            m_cols[ic].button(
                MENU_SHORT_LABELS[mn],
                key=f"tm_{rs + ic}",
                type="primary" if st.session_state["current_menu"] == mn else "secondary",
                use_container_width=True,
                on_click=switch_menu_callback,
                args=(mn,),
            )

    if is_admin_user:
        st.markdown('<div class="nav-section-divider admin-div">🔐 관리자 재정 관리</div>', unsafe_allow_html=True)
        fc = st.columns(2, gap="small")
        for i_f, fn in enumerate(FINANCE_MENU_LIST):
            fc[i_f].button(
                MENU_SHORT_LABELS[fn],
                key=f"tfm_{i_f}",
                type="primary" if st.session_state["current_menu"] == fn else "secondary",
                use_container_width=True,
                on_click=switch_menu_callback,
                args=(fn,),
            )

if df is None or df.empty:
    st.warning(f"⚠️ {current_year}년 `교적부` 데이터가 비어 있거나 시트 공유 권한 확인이 필요합니다.")
    st.info(
        f"• 시트 주소: https://docs.google.com/spreadsheets/d/{ACTIVE_SHEET_ID}/edit\n"
        f"• 시트 우측 상단 [공유]에서 서비스 계정 이메일을 편집자로 추가한 뒤 [🔄 동기화]를 눌러주세요."
    )
    if st.button("🔄 지금 다시 불러오기", type="primary"):
        force_refresh_data()
    st.stop()

class_col = "학년(담임)" if "학년(담임)" in df.columns else ("반" if "반" in df.columns else "")
if not class_col:
    df["학년(담임)"] = "미배정"
    class_col = "학년(담임)"

req_cols = [
    "학생ID", "학년(담임)", "이름", "생년월일", "구분", "직책", "담당반",
    "등록일", "변동일", "학교", "부모(아빠/엄마)", "연락처", "주소", "비고1", "비고2",
]
available_cols = [c for c in req_cols if c in df.columns]

base_class_choices = sorted(
    list({safe_str(c) for c in df[class_col].dropna() if safe_str(c)} | set(DEFAULT_CLASS_TEMPLATES)),
    key=class_sort_key,
)
student_class_choices = sorted(
    list(
        {
            base_class_code(c)
            for c in df[class_col].dropna()
            if safe_str(c) and not is_staff_group_name(c) and base_class_code(c)
        }
        | set(STUDENT_CLASS_TEMPLATES)
    ),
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
st_count = len(active_students[~active_students["is_new_friend"]])
new_count = len(active_students[active_students["is_new_friend"]])

active_staff = df[(df["role"].isin(["teacher", "pastor"])) & (~df["is_inactive"])]
tc_count = len(active_staff[active_staff["role"] == "teacher"])
ps_count = len(active_staff[active_staff["role"] == "pastor"])

# 비활성 사유별 세부 집계
inactive_df = df[df["is_inactive"]]
total_inact = len(inactive_df)
mv_count = len(inactive_df[inactive_df["inactive_text"].str.contains("이사", na=False)])
gr_count = len(inactive_df[inactive_df["inactive_text"].str.contains("졸업", na=False)])
other_ch_count = len(inactive_df[inactive_df["inactive_text"].str.contains("타교회", na=False)])
no_show_count = len(inactive_df[inactive_df["inactive_text"].str.contains("안나옴", na=False)])
etc_inact_count = max(0, total_inact - mv_count - gr_count - other_ch_count - no_show_count)
active_sum_calc = len(df) - total_inact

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
    """역할별(학생/선생님·교역자/비활성)로 중복 없이 필요한 항목만 깔끔하게 표시"""
    is_edit = mode == "edit"
    t = target_dict or {}

    if is_edit:
        cur_inact = is_inactive_row(t)
        cur_g = get_gubun_value(t)
        if cur_inact:
            init_cat = "비활성"
        elif t.get("role") in ("teacher", "pastor"):
            init_cat = "선생님/교역자"
        else:
            init_cat = "학생/새친구"
    else:
        cur_g = "학생"
        init_cat = "학생/새친구"

    cat_opts = ["학생/새친구", "선생님/교역자", "비활성"] if is_edit else ["학생/새친구", "선생님/교역자"]
    cat = st.radio(
        "유형",
        cat_opts,
        index=cat_opts.index(init_cat),
        horizontal=True,
        label_visibility="collapsed",
        key=f"cat_{key_prefix}",
    )

    photo_key = f"photo_{key_prefix}"
    staged_photo = photo_picker_stable(
        "📎 프로필 사진 (앨범/파일)",
        "프로필 사진 촬영",
        photo_key,
        multiple=False,
    )

    with st.form(f"form_{key_prefix}"):
        c1, c2 = st.columns(2, gap="small")
        e_name = c1.text_input("이름 (필수)", value=safe_str(t.get("이름", "")), placeholder="예: 홍길동")

        cur_cls = safe_str(t.get(class_col, ""))
        e_pos = ""
        e_assigned_store = ""
        e_change = safe_str(t.get("변동일", ""))
        e_school = safe_str(t.get("학교", ""))
        e_parents = safe_str(t.get("부모(아빠/엄마)", ""))
        e_addr = safe_str(t.get("주소", ""))
        e_memo1 = get_memo1(t)
        e_memo2 = get_memo2(t)

        if cat == "학생/새친구":
            e_gubun = c2.selectbox("구분", ["학생", "새친구"], index=1 if cur_g == "새친구" else 0)
            st_opts = student_class_choices + (
                [cur_cls] if (cur_cls and cur_cls not in student_class_choices and not is_staff_group_name(cur_cls)) else []
            ) + ["✏️ 직접 입력"]
            sel_cls = c1.selectbox(
                "반 선택",
                st_opts,
                index=st_opts.index(cur_cls) if cur_cls in st_opts else 0,
            )
            bd_default = clamp_birth_date(
                parse_date_safe(t.get("생년월일", "")) if (is_edit and safe_str(t.get("생년월일", ""))) else datetime.date(2019, 1, 1)
            )
            e_birth = c2.date_input(
                "생년월일",
                value=bd_default,
                min_value=datetime.date(1920, 1, 1),
                max_value=datetime.date.today(),
            ).strftime("%Y-%m-%d")

            custom_cls = st.text_input("반 직접 입력 (위에서 '직접 입력' 선택 시)", value="") if sel_cls == "✏️ 직접 입력" else ""
            e_class = custom_cls.strip() if (sel_cls == "✏️ 직접 입력" and custom_cls.strip()) else (cur_cls if sel_cls == "✏️ 직접 입력" else sel_cls)

            e_phone = st.text_input("연락처", value=safe_str(t.get("연락처", "")), placeholder="예: 010-0000-0000")
            e_memo1 = st.text_input("비고", value=e_memo1)

            with st.expander("📂 추가 정보 (학교 · 부모 · 주소 · 등록일 · 특이사항)", expanded=False):
                ec1, ec2 = st.columns(2, gap="small")
                e_school = ec1.text_input("학교", value=e_school)
                e_parents = ec2.text_input("부모(아빠/엄마)", value=e_parents)
                e_addr = st.text_input("주소", value=e_addr)
                e_reg = st.text_input(
                    "등록일 (YYYY-MM-DD)",
                    value=safe_str(t.get("등록일", "")) or datetime.date.today().strftime("%Y-%m-%d"),
                )
                e_memo2 = st.text_area("특이사항 (비고2)", value=e_memo2)

        elif cat == "선생님/교역자":
            st_g_opts = ["선생님", "전도사님", "목사님"]
            e_gubun = c2.selectbox("구분", st_g_opts, index=st_g_opts.index(cur_g) if cur_g in st_g_opts else 0)

            grp_opts = ["선생님", "교역자"] + (
                [cur_cls] if (cur_cls and cur_cls not in ("선생님", "교역자")) else []
            ) + ["✏️ 직접 입력"]
            def_grp = cur_cls if cur_cls in grp_opts else ("교역자" if e_gubun in ("목사님", "전도사님") else "선생님")
            sel_grp = c1.selectbox("소속 그룹", grp_opts, index=grp_opts.index(def_grp))

            cur_pos = safe_str(t.get("staff_pos", t.get("직책", ""))) or "없음"
            pos_opts = STAFF_POSITIONS + ([cur_pos] if cur_pos not in STAFF_POSITIONS else [])
            sel_pos = c2.selectbox("직책 (부장·부감·총무·회계)", pos_opts, index=pos_opts.index(cur_pos))
            e_pos = "" if sel_pos == "없음" else sel_pos

            custom_grp = st.text_input("소속 그룹 직접 입력 ('직접 입력' 선택 시)", value="") if sel_grp == "✏️ 직접 입력" else ""
            e_class = custom_grp.strip() if (sel_grp == "✏️ 직접 입력" and custom_grp.strip()) else ("선생님" if sel_grp == "✏️ 직접 입력" else sel_grp)

            a1, a2 = st.columns([1.4, 1.0], gap="small")
            cur_ac = safe_str(t.get("assigned_class", "")) or "없음"
            ac_opts = ["없음"] + student_class_choices + (
                [cur_ac] if (cur_ac != "없음" and cur_ac not in student_class_choices) else []
            )
            sel_ac = a1.selectbox("담당반", ac_opts, index=ac_opts.index(cur_ac))
            cur_ar = safe_str(t.get("assigned_role", "담임"))
            sel_ar = a2.selectbox("반 역할", ["담임", "보조"], index=1 if cur_ar == "보조" else 0)
            e_assigned_store = format_assigned_storage(sel_ac, sel_ar)

            b1, b2 = st.columns(2, gap="small")
            bd_default = clamp_birth_date(
                parse_date_safe(t.get("생년월일", "")) if (is_edit and safe_str(t.get("생년월일", ""))) else datetime.date(1985, 1, 1)
            )
            e_birth = b1.date_input(
                "생년월일",
                value=bd_default,
                min_value=datetime.date(1920, 1, 1),
                max_value=datetime.date.today(),
            ).strftime("%Y-%m-%d")
            e_phone = b2.text_input("연락처", value=safe_str(t.get("연락처", "")))
            e_memo1 = st.text_input("비고", value=e_memo1)

            with st.expander("📂 추가 정보 (주소 · 등록일 · 특이사항)", expanded=False):
                e_addr = st.text_input("주소", value=e_addr)
                e_reg = st.text_input(
                    "등록일 (YYYY-MM-DD)",
                    value=safe_str(t.get("등록일", "")) or datetime.date.today().strftime("%Y-%m-%d"),
                )
                e_memo2 = st.text_area("특이사항 (비고2)", value=e_memo2)

        else:  # 비활성
            cur_reason = get_inactive_display_text(t)
            r_opts = INACTIVE_REASONS + ["직접입력"]
            r_idx = r_opts.index(cur_reason) if cur_reason in INACTIVE_REASONS else (len(r_opts) - 1 if cur_reason else 0)
            sel_reason = c2.selectbox("비활성 사유", r_opts, index=r_idx)
            custom_reason = st.text_input(
                "사유 직접 입력 ('직접입력' 선택 시)",
                value=cur_reason if sel_reason == "직접입력" else "",
            )
            final_reason = (custom_reason.strip() or "안나옴") if sel_reason == "직접입력" else sel_reason
            e_gubun = final_reason if final_reason in INACTIVE_REASONS else f"비활성: {final_reason}"
            e_class = c1.selectbox(
                "기존 반/그룹",
                base_class_choices,
                index=base_class_choices.index(cur_cls) if cur_cls in base_class_choices else 0,
            )
            e_change = c2.text_input("변동일 (YYYY-MM-DD)", value=e_change or datetime.date.today().strftime("%Y-%m-%d"))
            e_birth = safe_str(t.get("생년월일", ""))
            e_phone = safe_str(t.get("연락처", ""))
            e_reg = safe_str(t.get("등록일", ""))
            e_memo1 = st.text_input("비고", value=e_memo1)

        btn_txt = "💾 수정 저장" if is_edit else "✨ 등록하기"
        if st.form_submit_button(btn_txt, type="primary", use_container_width=True):
            if not e_name.strip():
                st.error("이름을 입력해주세요.")
                return None, None
            return {
                "이름": e_name.strip(),
                "소속": e_class,
                "구분": e_gubun,
                "직책": e_pos,
                "담당반": e_assigned_store,
                "생년월일": e_birth,
                "등록일": e_reg.strip(),
                "변동일": e_change.strip(),
                "학교": e_school.strip(),
                "부모": e_parents.strip(),
                "연락처": e_phone.strip(),
                "주소": e_addr.strip(),
                "비고1": e_memo1.strip(),
                "비고2": e_memo2.strip(),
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
            col_i.info("등록된 사진이 없습니다.")
        inact_txt = get_inactive_display_text(target_dict)
        if inact_txt:
            col_i.error(f"비활성: {inact_txt}")

        c1, c2 = col_f.columns(2, gap="small")
        c1.markdown(f"**이름**: {safe_str(target_dict.get('이름', ''))}")
        c2.markdown(f"**소속**: {get_class_display_title(target_dict.get(class_col, ''), df, class_col)}")
        c1.markdown(f"**구분**: {get_gubun_value(target_dict)}")
        if target_dict.get("role") in ("teacher", "pastor"):
            asgn_disp = f"{safe_str(target_dict.get('assigned_class', ''))} {safe_str(target_dict.get('assigned_role', ''))}".strip() or "-"
            c2.markdown(f"**직책 / 담당반**: {safe_str(target_dict.get('staff_pos', '')) or '-'} / {asgn_disp}")
        else:
            c2.markdown(f"**학교**: {safe_str(target_dict.get('학교', '')) or '-'}")
        c1.markdown(f"**생년월일**: {safe_str(target_dict.get('생년월일', '')) or '-'}")
        c2.markdown(f"**연락처**: {safe_str(target_dict.get('연락처', '')) or '-'}")
        c1.markdown(f"**등록일**: {safe_str(target_dict.get('등록일', '')) or '-'}")
        c2.markdown(f"**변동일**: {safe_str(target_dict.get('변동일', '')) or '-'}")
        st.markdown(f"**부모(아빠/엄마)**: {safe_str(target_dict.get('부모(아빠/엄마)', '')) or '-'}")
        st.markdown(f"**주소**: {safe_str(target_dict.get('주소', '')) or '-'}")
        st.markdown(f"**비고1**: {get_memo1(target_dict) or '-'}")
        st.markdown(f"**비고2 (특이사항)**: {get_memo2(target_dict) or '-'}")

    with tab_edit:
        fields, media_info = render_streamlined_member_form(
            "edit",
            f"ed_{current_year}_{target_dict['sheet_row']}",
            target_dict,
        )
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
                    actual_h = ensure_roster_columns(
                        ws,
                        safe_get_headers(ws, headers),
                        ["구분", "직책", "담당반", "비고1", "비고2", "사진"],
                    )
                    umap = {
                        "이름": fields["이름"],
                        "학년(담임)": fields["소속"],
                        "반": fields["소속"],
                        "생년월일": fields["생년월일"],
                        "구분": fields["구분"],
                        "학교상태": fields["구분"],
                        "직책": fields["직책"],
                        "담당반": fields["담당반"],
                        "등록일": fields["등록일"],
                        "변동일": fields["변동일"],
                        "학교": fields["학교"],
                        "부모(아빠/엄마)": fields["부모"],
                        "연락처": fields["연락처"],
                        "주소": fields["주소"],
                        "비고1": fields["비고1"],
                        "비고": fields["비고1"],
                        "비고2": fields["비고2"],
                        "사진": p_url,
                    }
                    cells = [
                        gspread.Cell(r_idx, actual_h.index(k) + 1, str(v))
                        for k, v in umap.items()
                        if k in actual_h
                    ]
                    if cells:
                        chunked_update(ws, cells)
                finish_and_return(f"✅ '{fields['이름']}' 정보가 저장되었습니다.", reset_media_keys=p_key)
            except Exception as err:
                st.error(f"❌ 저장 실패: {format_api_error(err)}")

    with tab_del:
        t_nm = safe_str(target_dict.get("이름", ""))
        t_cls = safe_str(target_dict.get(class_col, ""))
        st.warning(f"⚠️ '{t_nm}' ({t_cls}) 님을 교적부에서 영구 삭제합니다.")
        ok_del = st.checkbox("위 인원을 교적부에서 삭제하는 것에 동의합니다.", key=f"cdel_{target_dict['sheet_row']}")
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
    tt_inact = f"이사 {mv_count} / 졸업 {gr_count} / 안나옴 {no_show_count} / 타교회 {other_ch_count} / 기타 {etc_inact_count}"
    st.markdown(
        f"<div class='summary-strip'>"
        f"<div class='summary-chip' title='일반 {st_count}명 · 새친구 {new_count}명'>학생 <b>{st_count + new_count}</b><span style='color:#64748b;font-size:0.76rem;'> (새{new_count})</span></div>"
        f"<div class='summary-chip' title='선생님 {tc_count}명 · 교역자 {ps_count}명'>교사·교역 <b>{tc_count + ps_count}</b></div>"
        f"<div class='summary-chip' title='{esc(tt_inact)}'>비활성 <b>{total_inact}</b></div>"
        f"<div class='summary-chip highlight'>활동총합 <b>{active_sum_calc}</b></div>"
        f"</div>",
        unsafe_allow_html=True,
    )

    h1, h2 = st.columns([2.2, 1.2], gap="small")
    h1.markdown("#### 🏫 반별 명단 및 반편성")
    h2.button(
        "✅ 출석체크",
        type="primary",
        use_container_width=True,
        on_click=switch_menu_callback,
        args=("✅ 출석", "전체보기"),
    )

    existing_classes_sorted = sorted([str(c) for c in df[class_col].unique() if safe_str(c)], key=class_sort_key)
    class_display_map = {c: get_class_display_title(c, df, class_col) for c in existing_classes_sorted}

    fc1, fc2, fc3, fc4 = st.columns([2.0, 1.5, 0.9, 1.1], gap="small")
    search_query = fc1.text_input("🔍 이름/비고 검색", placeholder="이름, 직책, 담당반, 학교, 비고 검색")
    sel_class_view = fc2.selectbox(
        "반 선택",
        ["전체반"] + existing_classes_sorted,
        format_func=lambda x: "전체반" if x == "전체반" else class_display_map.get(x, x),
    )
    pc_cols = fc3.selectbox("PC 열 수", [4, 5], index=0 if st.session_state["pc_grid_cols"] == 4 else 1)
    st.session_state["pc_grid_cols"] = pc_cols
    show_inactive_class = fc4.toggle("비활성 인원 표시", value=False)

    with st.expander("🛠️ 반편성 / 담임·보조·직책 일괄 지정"):
        tab_hr, tab_assign, tab_rename = st.tabs(["🧑‍🏫 담임·보조·직책 일괄 지정", "👥 인원 반편성 이동", "✏️ 반 이름 일괄 수정"])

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
                        r1.markdown(
                            f"<div style='padding-top:9px; font-weight:700;'>🧑‍🏫 {esc(tr['이름'])} "
                            f"<span style='font-size:0.78rem; color:#64748b;'>({esc(tr.get(class_col, ''))})</span></div>",
                            unsafe_allow_html=True,
                        )
                        sp = r2.selectbox("직책", p_opts, index=p_opts.index(c_pos), label_visibility="collapsed", key=f"hp_{current_year}_{rid}")
                        sa = r3.selectbox("담당반", ac_o, index=ac_o.index(c_ac), label_visibility="collapsed", key=f"ha_{current_year}_{rid}")
                        sr = r4.selectbox("역할", ["담임", "보조"], index=1 if c_ar == "보조" else 0, label_visibility="collapsed", key=f"hr_{current_year}_{rid}")
                        hr_updates[rid] = ("" if sp == "없음" else sp, format_assigned_storage(sa, sr))

                    if st.form_submit_button("💾 직책·담당반 일괄 저장", type="primary", use_container_width=True):
                        try:
                            with st.spinner("저장 중..."):
                                ah = ensure_roster_columns(ws, safe_get_headers(ws, headers), ["직책", "담당반"])
                                pi = ah.index("직책") + 1
                                ai = ah.index("담당반") + 1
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
            st.caption("대상 인원을 고른 뒤 배정할 반(예: 1-1~3-4, 선생님 등)으로 한 번에 이동할 수 있습니다.")
            all_opts = df.apply(
                lambda r: f"[{safe_str(r.get(class_col, ''))}] {safe_str(r.get('이름', ''))} ({r['role_label']}) (행{r['sheet_row']})",
                axis=1,
            ).tolist()
            sel_tgts = st.multiselect("대상 선택", all_opts)
            bc1, bc2 = st.columns(2, gap="small")
            tc_ch = bc1.selectbox("배정 반/그룹 선택", base_class_choices + ["✏️ 직접 입력"])
            tc_txt = bc2.text_input("새 반/그룹 직접 입력", placeholder="예: 1-1 또는 선생님") if tc_ch == "✏️ 직접 입력" else ""
            final_tc = tc_txt.strip() if tc_ch == "✏️ 직접 입력" else tc_ch

            if st.button("📌 선택 인원 반편성 적용", type="primary", use_container_width=True):
                if not sel_tgts or not final_tc:
                    st.error("대상 인원과 배정할 반을 선택해주세요.")
                else:
                    try:
                        with st.spinner("반편성 반영 중..."):
                            ah = safe_get_headers(ws, headers)
                            cells = []
                            for ls in sel_tgts:
                                m = re.search(r"\(행(\d+)\)$", ls)
                                if m:
                                    ri = int(m.group(1))
                                    for ck in ["학년(담임)", "반"]:
                                        if ck in ah:
                                            cells.append(gspread.Cell(ri, ah.index(ck) + 1, final_tc))
                            if cells:
                                chunked_update(ws, cells)
                        finish_and_return(f"✅ {len(sel_tgts)}명 → '{final_tc}' 반편성 완료!")
                    except Exception as err:
                        st.error(f"❌ 반편성 오류: {format_api_error(err)}")

        with tab_rename:
            st.caption("특정 반 전체 인원의 '학년(담임)' 이름을 한 번에 수정합니다.")
            rn1, rn2 = st.columns(2, gap="small")
            src_c = rn1.selectbox("변경할 기존 반", existing_classes_sorted, key="rn_src")
            dst_c = rn2.text_input("새 반 이름", value=src_c, key="rn_dst")
            if st.button("💾 반 이름 전체 반영", type="primary", use_container_width=True):
                if not dst_c.strip():
                    st.error("새 반 이름을 입력해주세요.")
                else:
                    try:
                        with st.spinner("수정 중..."):
                            rows = df[df[class_col] == src_c]["sheet_row"].tolist()
                            ah = safe_get_headers(ws, headers)
                            cells_rn = [
                                gspread.Cell(int(ri), ah.index(ck) + 1, dst_c.strip())
                                for ri in rows
                                for ck in ["학년(담임)", "반"]
                                if ck in ah
                            ]
                            if cells_rn:
                                chunked_update(ws, cells_rn)
                        finish_and_return(f"✅ '{src_c}' → '{dst_c.strip()}' ({len(rows)}명) 변경 완료!")
                    except Exception as err:
                        st.error(f"❌ 반 이름 수정 오류: {format_api_error(err)}")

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
            def _student_sort(r):
                if r["is_inactive"]:
                    return (9, 99, 99, 99, 9, safe_str(r["이름"]))
                if r["role"] in ("teacher", "pastor"):
                    return get_teacher_sort_tuple(r)
                return (4 if r["is_new_friend"] else 5, 0, 0, 0, 0, safe_str(r["이름"]))
            group["_s"] = group.apply(_student_sort, axis=1)
        group = group.sort_values(by="_s")

        if is_staff_grp:
            cnt_lbl = f"활성 {len(group[~group['is_inactive']])}명"
        else:
            cnt_lbl = f"학생 {len(group[(~group['is_inactive']) & (group['role'] == 'student')])}명"

        ext_teachers = []
        if not is_staff_grp and not search_query:
            in_rows = set(group["sheet_row"].astype(int).tolist())
            ext_teachers = [
                t for t in get_teachers_for_class(cls_str, df, class_col)
                if int(t["sheet_row"]) not in in_rows
            ]

        with st.container(border=True):
            st.markdown('<div class="class-group-box"></div>', unsafe_allow_html=True)
            st.markdown(
                f"<div class='class-header'>{esc(cls_title)} "
                f"<span style='font-size:0.84rem; font-weight:600;'>({cnt_lbl})</span></div>",
                unsafe_allow_html=True,
            )

            # 반 상단 담임 / 보조선생님 미니 프로필 카드
            if ext_teachers:
                hr_cols = st.columns(min(pc_cols, max(1, len(ext_teachers))), gap="small")
                for hi, td in enumerate(ext_teachers):
                    pu = normalize_media_url(td.get("사진", ""))
                    is_sub = td.get("assigned_role") == "보조"
                    t_icon = "✝️" if td.get("role") == "pastor" else "🧑‍🏫"
                    pos_b = f"<span class='badge-pos'>{esc(td['staff_pos'])}</span>" if safe_str(td.get("staff_pos", "")) else ""
                    role_b = "<span class='badge-sub'>보조</span>" if is_sub else "<span class='badge-hr'>담임</span>"
                    card_cls = "assist-card" if is_sub else "homeroom-card"

                    with hr_cols[hi % len(hr_cols)]:
                        with st.container(border=True):
                            st.markdown(f'<div class="compact-member-card {card_cls}"></div>', unsafe_allow_html=True)
                            hc1, hc2, hc3 = st.columns([1.2, 3.3, 0.9], gap="small")
                            with hc1:
                                if pu.startswith("http"):
                                    av = f'<img src="{pu}" loading="lazy" class="simple-avatar">'
                                else:
                                    av = f'<div class="simple-avatar-icon">{t_icon}</div>'
                                st.markdown(f"<div class='member-photo-col'>{av}</div>", unsafe_allow_html=True)
                            with hc2:
                                st.markdown(
                                    f"<div class='member-name-line'><b>{esc(td['이름'])}</b>{role_b}{pos_b}</div>",
                                    unsafe_allow_html=True,
                                )
                            with hc3:
                                if st.button("✏️", key=f"bhr_{current_year}_{cls_idx}_{td['sheet_row']}", help="정보 수정"):
                                    edit_student_dialog(td)

            # PC 4~5열 / 모바일 자동 1열 인원 카드
            members = list(group.iterrows())
            for i in range(0, len(members), pc_cols):
                cols = st.columns(pc_cols, gap="small")
                for j in range(pc_cols):
                    if i + j < len(members):
                        _, r = membe
