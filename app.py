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

# 일반사용자 핵심 메뉴 (6개, 3×2 간소화 배치)
USER_MENUS = [
    "🏫 반", "✅ 출석", "🎂 생일",
    "🙏 기도순서", "📝 주보", "⚙️ 행사",
]
# 관리자 전용 운영 메뉴 (3개)
ADMIN_OPS_MENUS = [
    "📋 교적부 관리", "🌱 새친구", "📊 통계",
]
# 관리자 전용 재정 메뉴 (2개)
FINANCE_MENU_LIST = ["🧾 비용집행관리", "💰 교사 회비 사용내역"]
ADMIN_ONLY_MENUS = set(ADMIN_OPS_MENUS + FINANCE_MENU_LIST)
FINANCE_MENUS = ADMIN_ONLY_MENUS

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


def safe_container(**kwargs):
    """Streamlit 버전과 무관하게 key 인자를 안전하게 지원하는 컨테이너 래퍼"""
    try:
        return st.container(**kwargs)
    except TypeError:
        kwargs.pop("key", None)
        return st.container(**kwargs)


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
# 글로벌 CSS: 불필요 영역 제거 + 상단 겹침 방지 + 반응형 Grid (폴드7 접힘/펼침 + PC)
# ==========================================
pc_cols_css = int(st.session_state.get("pc_grid_cols", 5))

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

    /* 숨김 마커 요소가 차지하는 빈 세로/그리드 공간 완전 제거 */
    div[data-testid="stElementContainer"]:has(.top-nav-marker),
    div[data-testid="stElementContainer"]:has(.class-group-box),
    div[data-testid="stElementContainer"]:has(.mgrid-flag),
    div[data-testid="stElementContainer"]:has(.agrid-flag),
    div[data-testid="stElementContainer"]:has(.filter-grid-flag),
    div[data-testid="stElementContainer"]:has(.att-qgrid-flag),
    div.element-container:has(.att-qgrid-flag),
    div.element-container:has(.top-nav-marker),
    div.element-container:has(.class-group-box),
    div.element-container:has(.mgrid-flag),
    div.element-container:has(.agrid-flag),
    div.element-container:has(.filter-grid-flag) {{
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
        padding: 0.35rem 0.6rem 5rem 0.6rem !important;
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
        min-height: 38px !important;
        border-radius: 9px !important;
        font-size: 0.92rem !important;
    }}
    button {{
        min-height: 36px !important;
        border-radius: 9px !important;
        font-weight: 700 !important;
    }}

    /* 2. 상단 구분형 메뉴바 (stMarkdownContainer 음수 여백 제거로 글자 겹침 원천 차단) */
    div[data-testid="stMarkdownContainer"]:has(.top-brand-bar),
    div[data-testid="stMarkdownContainer"]:has(.nav-section-divider),
    div[data-testid="stMarkdown"]:has(.top-brand-bar),
    div[data-testid="stMarkdown"]:has(.nav-section-divider) {{
        margin: 0 !important;
        margin-bottom: 0 !important;
        padding: 0 !important;
        line-height: normal !important;
    }}
    div[data-testid="stVerticalBlock"][class*="st-key-top_nav_box"],
    div[class*="st-key-top_nav_box"] > div[data-testid="stVerticalBlock"],
    div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .top-nav-marker),
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.top-nav-marker) {{
        background: linear-gradient(180deg, #eff6ff 0%, #f8fbff 100%) !important;
        border: 1.5px solid #bfdbfe !important;
        border-radius: 14px !important;
        padding: 10px 10px 12px 10px !important;
        margin-bottom: 10px !important;
        box-shadow: 0 2px 8px rgba(3, 102, 214, 0.06);
        gap: 8px !important;
    }}
    div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .top-nav-marker) div[data-testid="stHorizontalBlock"],
    div[class*="st-key-top_nav_box"] div[data-testid="stHorizontalBlock"] {{
        display: flex !important;
        flex-direction: row !important;
        flex-wrap: nowrap !important;
        gap: 6px !important;
        align-items: center !important;
        margin: 0 !important;
    }}
    div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .top-nav-marker) div[data-testid="stHorizontalBlock"] > div[data-testid="column"],
    div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .top-nav-marker) div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"],
    div[class*="st-key-top_nav_box"] div[data-testid="stHorizontalBlock"] > div[data-testid="column"],
    div[class*="st-key-top_nav_box"] div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"] {{
        flex: 1 1 0 !important;
        min-width: 0 !important;
        width: auto !important;
    }}
    div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .top-nav-marker) button,
    div[class*="st-key-top_nav_box"] button {{
        min-height: 36px !important;
        height: 36px !important;
        padding: 2px 4px !important;
        border-radius: 9px !important;
        line-height: 1.15 !important;
    }}
    div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .top-nav-marker) button p,
    div[class*="st-key-top_nav_box"] button p {{
        font-size: 0.86rem !important;
        white-space: nowrap !important;
        letter-spacing: -0.3px !important;
        margin: 0 !important;
    }}
    .top-brand-bar {{
        display: flex;
        align-items: center;
        justify-content: space-between;
        padding: 2px 2px 8px 2px;
        margin: 0 0 2px 0;
        border-bottom: 1.5px solid #dbeafe;
        gap: 6px;
        line-height: 1.4;
    }}
    .top-brand-title {{
        font-size: 1.05rem;
        font-weight: 800;
        color: #0b4ea2;
        line-height: 1.4;
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
    }}
    .role-pill {{
        font-size: 0.74rem;
        font-weight: 800;
        padding: 3px 9px;
        border-radius: 999px;
        white-space: nowrap;
    }}
    .role-admin {{
        background: #dbeafe;
        color: #1d4ed8;
        border: 1px solid #93c5fd;
    }}
    .role-user {{
        background: #ecfdf5;
        color: #047857;
        border: 1px solid #6ee7b7;
    }}
    .nav-section-divider {{
        font-size: 0.78rem;
        font-weight: 800;
        line-height: 1.4;
        color: #1e3a8a;
        background: #e8f1ff;
        border-left: 3.5px solid #0366d6;
        border-radius: 6px;
        margin: 4px 0 2px 0;
        padding: 4px 8px;
        display: flex;
        align-items: center;
        gap: 4px;
    }}
    .nav-section-divider.ops-div {{
        color: #3730a3;
        background: #eef2ff;
        border-left-color: #4f46e5;
    }}
    .nav-section-divider.admin-div {{
        color: #9a3412;
        background: #fff7ed;
        border-left-color: #ea580c;
    }}

    /* 3. 현황 요약 바 & 라디오 알약 */
    .summary-strip {{
        display: flex;
        flex-wrap: wrap;
        gap: 5px;
        background: #f8fafc;
        border: 1px solid #dce4ec;
        border-radius: 10px;
        padding: 6px 7px;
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
        font-size: 0.83rem;
        line-height: 1.25;
        white-space: nowrap;
    }}
    .summary-chip b {{
        color: #0366d6;
        font-size: 0.94rem;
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
        font-size: 1rem;
        margin: 0 0 4px 0;
        border-left: 4px solid #0366d6;
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 6px;
        flex-wrap: wrap;
    }}
    .att-cls-pill {{
        font-size: 0.78rem;
        font-weight: 800;
        padding: 2px 9px;
        border-radius: 999px;
        white-space: nowrap;
    }}
    .att-cls-done {{
        background: #dcfce7;
        color: #166534;
        border: 1px solid #86efac;
    }}
    .att-cls-todo {{
        background: #f1f5f9;
        color: #64748b;
        border: 1px solid #cbd5e1;
    }}

    /* 반별 명단 헤더 우측 '✅ 출석' 바로가기 버튼 (폴드7/모바일에서도 1줄 고정) */
    div[data-testid="stVerticalBlock"][class*="st-key-cls_hdr_row_"],
    div[class*="st-key-cls_hdr_row_"] > div[data-testid="stVerticalBlock"],
    div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .class-hdr-with-btn) {{
        position: relative !important;
        gap: 0 !important;
        margin: 0 0 4px 0 !important;
    }}
    .class-hdr-with-btn {{
        padding-right: 78px !important;
        margin-bottom: 0 !important;
        min-height: 38px;
    }}
    div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .class-hdr-with-btn) > div[data-testid="stElementContainer"]:has(button),
    div[data-testid="stVerticalBlock"]:has(> div.element-container > div[data-testid="stMarkdown"] .class-hdr-with-btn) > div.element-container:has(button) {{
        position: absolute !important;
        top: 50% !important;
        right: 6px !important;
        transform: translateY(-50%) !important;
        width: 68px !important;
        min-width: 68px !important;
        margin: 0 !important;
        z-index: 4 !important;
    }}
    div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .class-hdr-with-btn) button,
    div[data-testid="stVerticalBlock"]:has(> div.element-container > div[data-testid="stMarkdown"] .class-hdr-with-btn) button {{
        height: 28px !important;
        min-height: 28px !important;
        width: 68px !important;
        min-width: 68px !important;
        padding: 0 4px !important;
        border-radius: 7px !important;
        background: #ffffff !important;
        border: 1px solid #93c5fd !important;
        color: #0366d6 !important;
    }}
    div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .class-hdr-with-btn) button p,
    div[data-testid="stVerticalBlock"]:has(> div.element-container > div[data-testid="stMarkdown"] .class-hdr-with-btn) button p {{
        font-size: 0.78rem !important;
        margin: 0 !important;
        white-space: nowrap !important;
    }}

    /* 반별 빠른 출석 선택/현황판 그리드 */
    div[data-testid="stVerticalBlock"][class*="st-key-att_quick_grid"],
    div[class*="st-key-att_quick_grid"] > div[data-testid="stVerticalBlock"],
    div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .att-qgrid-flag) {{
        display: grid !important;
        grid-template-columns: repeat(auto-fill, minmax(126px, 1fr)) !important;
        gap: 5px !important;
        width: 100% !important;
    }}
    div[class*="st-key-att_quick_grid"] button,
    div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .att-qgrid-flag) button {{
        min-height: 34px !important;
        height: 34px !important;
        padding: 2px 6px !important;
        border-radius: 9px !important;
    }}
    div[class*="st-key-att_quick_grid"] button p,
    div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .att-qgrid-flag) button p {{
        font-size: 0.82rem !important;
        white-space: nowrap !important;
        overflow: hidden !important;
        text-overflow: ellipsis !important;
        margin: 0 !important;
    }}

    /* 4. 반별 필터 바 압축 (모바일에서 세로 공간 낭비 방지) */
    div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .filter-grid-flag),
    div[data-testid="stVerticalBlock"][class*="st-key-roster_filter_bar"],
    div[class*="st-key-roster_filter_bar"] > div[data-testid="stVerticalBlock"] {{
        display: grid !important;
        grid-template-columns: 2fr 1.4fr 0.85fr 1fr !important;
        gap: 8px !important;
        align-items: end !important;
    }}

    /* 5. 반응형 명단 / 출석 CSS Grid (중첩 st.columns 완전 제거 -> 깨짐 원천 차단) */
    div[data-testid="stVerticalBlock"][class*="st-key-mgrid_"],
    div[class*="st-key-mgrid_"] > div[data-testid="stVerticalBlock"],
    div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .mgrid-flag),
    div[data-testid="stVerticalBlock"]:has(> div.element-container > div[data-testid="stMarkdown"] .mgrid-flag),
    div[data-testid="stVerticalBlock"][class*="st-key-agrid_"],
    div[class*="st-key-agrid_"] > div[data-testid="stVerticalBlock"],
    div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .agrid-flag),
    div[data-testid="stVerticalBlock"]:has(> div.element-container > div[data-testid="stMarkdown"] .agrid-flag) {{
        display: grid !important;
        grid-template-columns: repeat({pc_cols_css}, minmax(0, 1fr)) !important;
        gap: 8px !important;
        align-items: stretch !important;
        width: 100% !important;
    }}

    div[data-testid="stVerticalBlock"][class*="st-key-mgrid_"] > div,
    div[class*="st-key-mgrid_"] > div[data-testid="stVerticalBlock"] > div,
    div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .mgrid-flag) > div,
    div[data-testid="stVerticalBlock"]:has(> div.element-container > div[data-testid="stMarkdown"] .mgrid-flag) > div,
    div[data-testid="stVerticalBlock"][class*="st-key-agrid_"] > div,
    div[class*="st-key-agrid_"] > div[data-testid="stVerticalBlock"] > div,
    div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .agrid-flag) > div,
    div[data-testid="stVerticalBlock"]:has(> div.element-container > div[data-testid="stMarkdown"] .agrid-flag) > div {{
        width: 100% !important;
        min-width: 0 !important;
        max-width: 100% !important;
        height: 100% !important;
        margin: 0 !important;
    }}

    /* 5-1. Streamlit 기본 stMarkdownContainer 음수 하단여백(-1rem) 제거 -> 사진 하단 걸림/쏠림 원천 해결 */
    div[data-testid="stMarkdownContainer"]:has(.mcard-body),
    div[data-testid="stMarkdownContainer"]:has(.acard-av-wrap),
    div[data-testid="stMarkdownContainer"]:has(.class-header),
    div[data-testid="stMarkdownContainer"]:has(.summary-strip) {{
        margin: 0 !important;
        margin-bottom: 0 !important;
        padding: 0 !important;
        line-height: normal !important;
    }}
    div[data-testid="stMarkdown"]:has(.mcard-body),
    div[data-testid="stMarkdown"]:has(.acard-av-wrap),
    div[data-testid="stMarkdown"]:has(.class-header),
    div[data-testid="stMarkdown"]:has(.summary-strip) {{
        margin: 0 !important;
        padding: 0 !important;
    }}

    /* 6. 개별 인원 카드 (순수 HTML Flex 본문 + 우측 고정 ✏️ 버튼) */
    div[data-testid="stVerticalBlock"][class*="st-key-mcard_"],
    div[class*="st-key-mcard_"] > div[data-testid="stVerticalBlock"],
    div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .mcard-body),
    div[data-testid="stVerticalBlock"]:has(> div.element-container > div[data-testid="stMarkdown"] .mcard-body) {{
        position: relative !important;
        padding: 8px 10px !important;
        border-radius: 11px !important;
        border: 1px solid #dce4ec !important;
        background-color: #ffffff !important;
        gap: 0 !important;
        height: 100% !important;
        min-height: 68px !important;
        display: flex !important;
        flex-direction: column !important;
        justify-content: center !important;
        box-sizing: border-box !important;
        overflow: hidden !important;
        transition: border-color 0.15s ease, background-color 0.15s ease;
    }}
    div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .mcard-body):hover,
    div[data-testid="stVerticalBlock"][class*="st-key-mcard_"]:hover {{
        background-color: #f8fbff !important;
        border-color: #0366d6 !important;
    }}
    div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .mcard-body.is-hr),
    div[data-testid="stVerticalBlock"]:has(> div.element-container > div[data-testid="stMarkdown"] .mcard-body.is-hr) {{
        background-color: #eff6ff !important;
        border: 1.5px solid #93c5fd !important;
    }}
    div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .mcard-body.is-sub),
    div[data-testid="stVerticalBlock"]:has(> div.element-container > div[data-testid="stMarkdown"] .mcard-body.is-sub) {{
        background-color: #ecfdf5 !important;
        border: 1.5px solid #6ee7b7 !important;
    }}
    div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .mcard-body) > div[data-testid="stElementContainer"]:has(.mcard-body),
    div[data-testid="stVerticalBlock"]:has(> div.element-container > div[data-testid="stMarkdown"] .mcard-body) > div.element-container:has(.mcard-body) {{
        width: 100% !important;
        margin: 0 !important;
        padding: 0 !important;
    }}
    div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .mcard-body) div[data-testid="stMarkdownContainer"] p {{
        margin: 0 !important;
    }}

    /* 우측 중앙 고정 ✏️ 버튼 (어떤 화면 폭에서도 절대 찌그러지거나 사라지지 않음) */
    div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .mcard-body) > div[data-testid="stElementContainer"]:has(button),
    div[data-testid="stVerticalBlock"]:has(> div.element-container > div[data-testid="stMarkdown"] .mcard-body) > div.element-container:has(button) {{
        position: absolute !important;
        top: 50% !important;
        right: 6px !important;
        transform: translateY(-50%) !important;
        width: 32px !important;
        min-width: 32px !important;
        margin: 0 !important;
        padding: 0 !important;
        z-index: 5 !important;
    }}
    div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .mcard-body) div[data-testid="stButton"],
    div[data-testid="stVerticalBlock"]:has(> div.element-container > div[data-testid="stMarkdown"] .mcard-body) div[data-testid="stButton"] {{
        width: 32px !important;
        margin: 0 !important;
    }}
    div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .mcard-body) button,
    div[data-testid="stVerticalBlock"]:has(> div.element-container > div[data-testid="stMarkdown"] .mcard-body) button {{
        width: 32px !important;
        min-width: 32px !important;
        height: 32px !important;
        min-height: 32px !important;
        padding: 0 !important;
        border-radius: 8px !important;
        border: 1px solid #cbd5e1 !important;
        background-color: rgba(255, 255, 255, 0.92) !important;
        display: flex !important;
        align-items: center !important;
        justify-content: center !important;
        overflow: visible !important;
    }}
    div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .mcard-body) button p,
    div[data-testid="stVerticalBlock"]:has(> div.element-container > div[data-testid="stMarkdown"] .mcard-body) button p {{
        margin: 0 !important;
        padding: 0 !important;
        font-size: 0.95rem !important;
        line-height: 1 !important;
        white-space: nowrap !important;
    }}

    /* 카드 내부 순수 HTML Flex 레이아웃 */
    .mcard-body {{
        display: flex;
        align-items: center;
        gap: 8px;
        width: 100%;
        padding-right: 36px;
        min-height: 52px;
        box-sizing: border-box;
    }}
    .mcard-av-col {{
        flex: 0 0 auto;
        display: flex;
        flex-direction: column;
        align-items: center;
        justify-content: center;
        gap: 3px;
    }}
    .mcard-av {{
        width: 52px !important;
        height: 52px !important;
        min-width: 52px !important;
        min-height: 52px !important;
        border-radius: 9px !important;
        object-fit: cover !important;
        object-position: center 20% !important;
        display: block !important;
        margin: 0 !important;
        border: 1px solid #e2e8f0;
        background-color: #f8fafc;
        box-sizing: border-box !important;
    }}
    .mcard-av-icon {{
        width: 52px !important;
        height: 52px !important;
        min-width: 52px !important;
        min-height: 52px !important;
        border-radius: 9px !important;
        background-color: #eef6ff;
        border: 1px solid #dbeafe;
        display: flex;
        align-items: center;
        justify-content: center;
        font-size: 24px;
    }}
    .mcard-info {{
        flex: 1 1 auto;
        min-width: 0;
        display: flex;
        flex-direction: column;
        justify-content: center;
        gap: 3px;
    }}
    .mcard-name {{
        font-size: 0.98rem;
        line-height: 1.2;
        color: #111827;
        word-break: keep-all;
        overflow-wrap: break-word;
    }}
    .mcard-badges {{
        display: flex;
        flex-wrap: wrap;
        gap: 3px;
        align-items: center;
    }}
    .photo-under-badge {{
        display: inline-block;
        font-size: 0.68rem;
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
    }}
    .badge-hr {{
        font-size: 0.7rem;
        font-weight: 800;
        background: #0366d6;
        color: #ffffff;
        padding: 1px 6px;
        border-radius: 999px;
        white-space: nowrap;
    }}
    .badge-sub {{
        font-size: 0.7rem;
        font-weight: 800;
        background: #059669;
        color: #ffffff;
        padding: 1px 6px;
        border-radius: 999px;
        white-space: nowrap;
    }}
    .badge-pos {{
        font-size: 0.7rem;
        font-weight: 800;
        background: #fef3c7;
        color: #b45309;
        border: 1px solid #fcd34d;
        padding: 1px 6px;
        border-radius: 999px;
        white-space: nowrap;
    }}
    .badge-cls {{
        font-size: 0.7rem;
        font-weight: 800;
        background: #dbeafe;
        color: #1d4ed8;
        border: 1px solid #93c5fd;
        padding: 1px 6px;
        border-radius: 999px;
        white-space: nowrap;
    }}
    .badge-cls-sub {{
        font-size: 0.7rem;
        font-weight: 800;
        background: #d1fae5;
        color: #047857;
        border: 1px solid #6ee7b7;
        padding: 1px 6px;
        border-radius: 999px;
        white-space: nowrap;
    }}

    /* 7. 출석 카드 (중첩 columns 없이 가로 Flex 고정 · 좌측 사진 상하 균등 여백) */
    div[data-testid="stVerticalBlock"][class*="st-key-acard_"],
    div[class*="st-key-acard_"] > div[data-testid="stVerticalBlock"],
    div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .acard-av-wrap),
    div[data-testid="stVerticalBlock"]:has(> div.element-container > div[data-testid="stMarkdown"] .acard-av-wrap) {{
        display: flex !important;
        flex-direction: row !important;
        flex-wrap: nowrap !important;
        align-items: center !important;
        justify-content: flex-start !important;
        gap: 10px !important;
        padding: 8px 10px !important;
        border-radius: 11px !important;
        border: 1px solid #dce4ec !important;
        background-color: #ffffff !important;
        height: 100% !important;
        min-height: 68px !important;
        box-sizing: border-box !important;
    }}
    div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .acard-av-wrap) > div:first-child,
    div[data-testid="stVerticalBlock"]:has(> div.element-container > div[data-testid="stMarkdown"] .acard-av-wrap) > div:first-child {{
        flex: 0 0 auto !important;
        width: auto !important;
        margin: 0 !important;
        padding: 0 !important;
        display: flex !important;
        align-items: center !important;
    }}
    div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .acard-av-wrap) > div:last-child,
    div[data-testid="stVerticalBlock"]:has(> div.element-container > div[data-testid="stMarkdown"] .acard-av-wrap) > div:last-child {{
        flex: 1 1 auto !important;
        min-width: 0 !important;
        width: auto !important;
        margin: 0 !important;
        padding: 0 !important;
        display: flex !important;
        align-items: center !important;
    }}
    div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .acard-av-wrap) div[data-testid="stToggle"],
    div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .acard-av-wrap) div[data-testid="stCheckbox"] {{
        padding: 0 !important;
        margin: 0 !important;
        display: flex !important;
        align-items: center !important;
    }}
    div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .acard-av-wrap) div[data-testid="stToggle"] label {{
        margin: 0 !important;
        align-items: center !important;
    }}
    div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .acard-av-wrap) div[data-testid="stToggle"] label p {{
        font-size: 0.94rem !important;
        font-weight: 800 !important;
        color: #111827 !important;
        line-height: 1.2 !important;
        word-break: keep-all !important;
        margin: 0 !important;
    }}
    .acard-av-wrap {{
        display: flex;
        flex-direction: column;
        align-items: center;
        justify-content: center;
        gap: 3px;
        margin: 0;
        padding: 0;
    }}

    /* 8. 행사 사진 균일 격자 & 동영상 & 플로팅 버튼 */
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
        bottom: 66px;
        right: 14px;
        width: 40px;
        height: 40px;
        display: flex;
        align-items: center;
        justify-content: center;
        background-color: rgba(3, 102, 214, 0.88);
        color: #ffffff !important;
        border-radius: 50%;
        text-decoration: none;
        font-weight: 800;
        font-size: 1.05rem;
        box-shadow: 0 3px 10px rgba(0, 0, 0, 0.24);
        z-index: 999999;
    }}

    /* 9. 반응형 구간별 최적 열 수 (노트북 4열 / 폴드7 펼침 3열 / 폴드7 접힘·폰 2열) */
    @media (max-width: 1279px) {{
        div[data-testid="stVerticalBlock"][class*="st-key-mgrid_"],
        div[class*="st-key-mgrid_"] > div[data-testid="stVerticalBlock"],
        div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .mgrid-flag),
        div[data-testid="stVerticalBlock"]:has(> div.element-container > div[data-testid="stMarkdown"] .mgrid-flag),
        div[data-testid="stVerticalBlock"][class*="st-key-agrid_"],
        div[class*="st-key-agrid_"] > div[data-testid="stVerticalBlock"],
        div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .agrid-flag),
        div[data-testid="stVerticalBlock"]:has(> div.element-container > div[data-testid="stMarkdown"] .agrid-flag) {{
            grid-template-columns: repeat(4, minmax(0, 1fr)) !important;
        }}
    }}

    /* 갤럭시 폴드7 펼친 화면 / 태블릿 (600px ~ 959px): 3열 고정 -> 네모칸/✏️ 버튼 절대 깨지지 않음 */
    @media (max-width: 959px) {{
        div[data-testid="stVerticalBlock"][class*="st-key-mgrid_"],
        div[class*="st-key-mgrid_"] > div[data-testid="stVerticalBlock"],
        div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .mgrid-flag),
        div[data-testid="stVerticalBlock"]:has(> div.element-container > div[data-testid="stMarkdown"] .mgrid-flag),
        div[data-testid="stVerticalBlock"][class*="st-key-agrid_"],
        div[class*="st-key-agrid_"] > div[data-testid="stVerticalBlock"],
        div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .agrid-flag),
        div[data-testid="stVerticalBlock"]:has(> div.element-container > div[data-testid="stMarkdown"] .agrid-flag) {{
            grid-template-columns: repeat(3, minmax(0, 1fr)) !important;
            gap: 7px !important;
        }}
        /* 모바일/폴드에서는 PC 열 수 선택기 자동 숨김 & 필터바 2열 압축 */
        div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .filter-grid-flag),
        div[data-testid="stVerticalBlock"][class*="st-key-roster_filter_bar"],
        div[class*="st-key-roster_filter_bar"] > div[data-testid="stVerticalBlock"] {{
            grid-template-columns: 1.3fr 1fr !important;
            gap: 6px !important;
        }}
        div[class*="st-key-pc_cols_wrap"] {{
            display: none !important;
        }}
    }}

    /* 갤럭시 폴드7 접은 화면 / 일반 스마트폰 (<= 599px): 2열 촘촘 배치 -> 빈 공간 최소화 */
    @media (max-width: 599px) {{
        html {{
            font-size: {max(13.0, font_px - 1.0):.1f}px !important;
        }}
        .block-container,
        div[data-testid="stAppViewBlockContainer"] {{
            padding: 0.25rem 0.35rem 5rem 0.35rem !important;
        }}
        div[data-testid="stVerticalBlock"][class*="st-key-top_nav_box"],
        div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .top-nav-marker) {{
            padding: 8px 6px 10px 6px !important;
            gap: 6px !important;
        }}
        div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .top-nav-marker) button,
        div[class*="st-key-top_nav_box"] button {{
            min-height: 34px !important;
            height: 34px !important;
            padding: 1px 2px !important;
        }}
        div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .top-nav-marker) button p,
        div[class*="st-key-top_nav_box"] button p {{
            font-size: 0.8rem !important;
            letter-spacing: -0.5px !important;
        }}
        div[data-testid="stVerticalBlock"][class*="st-key-mgrid_"],
        div[class*="st-key-mgrid_"] > div[data-testid="stVerticalBlock"],
        div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .mgrid-flag),
        div[data-testid="stVerticalBlock"]:has(> div.element-container > div[data-testid="stMarkdown"] .mgrid-flag),
        div[data-testid="stVerticalBlock"][class*="st-key-agrid_"],
        div[class*="st-key-agrid_"] > div[data-testid="stVerticalBlock"],
        div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .agrid-flag),
        div[data-testid="stVerticalBlock"]:has(> div.element-container > div[data-testid="stMarkdown"] .agrid-flag) {{
            grid-template-columns: repeat(2, minmax(0, 1fr)) !important;
            gap: 5px !important;
        }}
        div[data-testid="stVerticalBlock"][class*="st-key-mcard_"],
        div[class*="st-key-mcard_"] > div[data-testid="stVerticalBlock"],
        div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .mcard-body),
        div[data-testid="stVerticalBlock"]:has(> div.element-container > div[data-testid="stMarkdown"] .mcard-body) {{
            padding: 6px 6px !important;
            min-height: 54px !important;
        }}
        .mcard-body {{
            gap: 5px;
            padding-right: 29px;
            min-height: 42px;
        }}
        .mcard-av,
        .mcard-av-icon {{
            width: 42px !important;
            height: 42px !important;
            min-width: 42px !important;
            min-height: 42px !important;
            font-size: 20px !important;
        }}
        .mcard-name {{
            font-size: 0.9rem;
        }}
        div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .mcard-body) > div[data-testid="stElementContainer"]:has(button),
        div[data-testid="stVerticalBlock"]:has(> div.element-container > div[data-testid="stMarkdown"] .mcard-body) > div.element-container:has(button) {{
            right: 4px !important;
            width: 27px !important;
            min-width: 27px !important;
        }}
        div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .mcard-body) div[data-testid="stButton"],
        div[data-testid="stVerticalBlock"]:has(> div.element-container > div[data-testid="stMarkdown"] .mcard-body) div[data-testid="stButton"] {{
            width: 27px !important;
        }}
        div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .mcard-body) button,
        div[data-testid="stVerticalBlock"]:has(> div.element-container > div[data-testid="stMarkdown"] .mcard-body) button {{
            width: 27px !important;
            min-width: 27px !important;
            height: 27px !important;
            min-height: 27px !important;
        }}
        div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .mcard-body) button p {{
            font-size: 0.82rem !important;
        }}
        div[data-testid="stVerticalBlock"][class*="st-key-acard_"],
        div[class*="st-key-acard_"] > div[data-testid="stVerticalBlock"],
        div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .acard-av-wrap) {{
            gap: 6px !important;
            padding: 6px 6px !important;
            min-height: 54px !important;
        }}
        div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .acard-av-wrap) div[data-testid="stToggle"] label p {{
            font-size: 0.86rem !important;
        }}
        div[data-testid="stVerticalBlock"][class*="st-key-att_quick_grid"],
        div[class*="st-key-att_quick_grid"] > div[data-testid="stVerticalBlock"],
        div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .att-qgrid-flag) {{
            grid-template-columns: repeat(3, minmax(0, 1fr)) !important;
            gap: 4px !important;
        }}
        div[class*="st-key-att_quick_grid"] button p,
        div[data-testid="stVerticalBlock"]:has(> div[data-testid="stElementContainer"] > div[data-testid="stMarkdown"] .att-qgrid-flag) button p {{
            font-size: 0.76rem !important;
            letter-spacing: -0.4px !important;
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
    .mgrid-flag,
    .agrid-flag,
    .filter-grid-flag,
    .att-qgrid-flag {{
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
                    if st.session_state["current_menu"] in ADMIN_ONLY_MENUS:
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
    if menu_name in ADMIN_ONLY_MENUS and not is_admin_user:
        menu_name = "🏫 반"
    st.session_state["current_menu"] = menu_name
    if class_filter is not None:
        st.session_state["att_focus_class"] = class_filter


def set_att_class_callback(class_filter: str):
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


def save_attendance_and_update_stats(
    ws_roster,
    ws_stat_target,
    df_all: pd.DataFrame,
    roster_headers: list,
    sel_w: str,
    target_date: datetime.date,
    att_updates: dict,
    is_skip: bool = False,
    update_meta: bool = False,
    guest_in: int = 0,
    event_text: str = "",
    custom_note: str = "",
) -> tuple:
    """
    반별 저장 및 전체 저장 공용 엔진 (동시 접속 덮어쓰기 방지):
    1) att_updates에 포함된 인원의 출석 셀만 정확히 업데이트 (다른 반 데이터 보존)
    2) 구글 시트의 해당 주차 출석 열 전체를 실시간 다시 읽어 전체 부서 합계 정확 재산출
    3) 주차별통계 시트도 실시간 조회해 중복 행 생성을 막고 기존 행사명/추가/비고 보존
    """
    ah = safe_get_headers(ws_roster, roster_headers)
    if sel_w in ah:
        tc = ah.index(sel_w) + 1
    else:
        tc = len(ah) + 1
        ensure_sheet_cols(ws_roster, tc)
        gs_retry(ws_roster.update_cell, 1, tc, sel_w)

    vdf = df_all[df_all.apply(lambda r: is_enrolled_at_date(r, target_date), axis=1)].copy()

    if is_skip:
        clear_cells = [gspread.Cell(int(r["sheet_row"]), tc, "") for _, r in vdf.iterrows()]
        if clear_cells:
            chunked_update(ws_roster, clear_cells)
        save_s, save_t = 0, 0
    else:
        if att_updates:
            cells_att = [gspread.Cell(int(rs), tc, "1" if v else "") for rs, v in att_updates.items()]
            chunked_update(ws_roster, cells_att)

        # 다른 반 선생님이 방금 저장한 출석까지 누락 없이 합산하기 위해 해당 열을 실시간 재조회
        live_col_vals = gs_retry(ws_roster.col_values, tc)

        def _live_val(s_row):
            idx = int(s_row) - 1
            return str(live_col_vals[idx]).strip() if 0 <= idx < len(live_col_vals) else ""

        vdf["_live_att"] = vdf["sheet_row"].apply(_live_val)
        for rs, v in att_updates.items():
            vdf.loc[vdf["sheet_row"] == int(rs), "_live_att"] = "1" if v else ""

        save_s = len(vdf[(vdf["role"] == "student") & (vdf["_live_att"] == "1")])
        save_t = len(vdf[(vdf["role"].isin(["teacher", "pastor"])) & (vdf["_live_att"] == "1")])

    # 주차별통계 시트 실시간 조회 (동시 첫 저장 시 중복 주차 행 방지)
    stat_all_vals = gs_retry(ws_stat_target.get_all_values)
    sh_cols = [str(h).strip() for h in stat_all_vals[0]] if len(stat_all_vals) > 0 else []
    norm = lambda x: re.sub(r"\s+", "", str(x))
    hmap = {norm(h): i for i, h in enumerate(sh_cols)}

    req_h = [
        "주차", "행사명", "유년부 재적", "유년부 출석", "추가",
        "유년부 합계", "교사재적", "교사출석", "총합", "비고", "업데이트일시",
    ]
    miss = [h for h in req_h if norm(h) not in hmap]
    if miss:
        sc = len(sh_cols) + 1
        ensure_sheet_cols(ws_stat_target, sc + len(miss))
        chunked_update(ws_stat_target, [gspread.Cell(1, sc + i, mh) for i, mh in enumerate(miss)])
        for mh in miss:
            sh_cols.append(mh)
            hmap[norm(mh)] = len(sh_cols) - 1

    wk_idx = hmap.get(norm("주차"), 0)
    existing_stat_row_num = None
    existing_stat_vals = []
    for r_offset, r_vals in enumerate(stat_all_vals[1:], start=2):
        if len(r_vals) > wk_idx and safe_str(r_vals[wk_idx]) == sel_w:
            existing_stat_row_num = r_offset
            existing_stat_vals = r_vals
            break

    # 반별 개별 저장 시 기존 행사명/추가인원/비고를 덮어쓰지 않고 유지
    final_guest = guest_in
    final_event = event_text
    final_note = custom_note
    if existing_stat_row_num is not None and not update_meta:
        def _get_live_stat_field(col_candidates, default_v=""):
            for cand in col_candidates:
                ci = hmap.get(norm(cand))
                if ci is not None and ci < len(existing_stat_vals):
                    return existing_stat_vals[ci]
            return default_v

        final_guest = parse_int_safe(_get_live_stat_field(["추가", "새친구추가예배"], guest_in))
        final_event = safe_str(_get_live_stat_field(["행사명"], event_text))
        final_note = safe_str(_get_live_stat_field(["비고", "내용(비고)"], custom_note))

    nrow = list(existing_stat_vals)[: len(sh_cols)] + [""] * max(0, len(sh_cols) - len(existing_stat_vals))
    vmap = {
        norm("주차"): sel_w,
        norm("행사명"): final_event,
        norm("유년부 재적"): len(vdf[vdf["role"] == "student"]),
        norm("유년부 출석"): save_s,
        norm("추가"): final_guest,
        norm("유년부 합계"): save_s + final_guest,
        norm("교사재적"): len(vdf[vdf["role"].isin(["teacher", "pastor"])]),
        norm("교사출석"): save_t,
        norm("총합"): save_s + final_guest + save_t,
        norm("비고"): final_note,
        norm("업데이트일시"): str(datetime.datetime.now()),
    }
    for k, v in vmap.items():
        if k in hmap:
            nrow[hmap[k]] = v

    if existing_stat_row_num is not None:
        chunked_update(
            ws_stat_target,
            [gspread.Cell(existing_stat_row_num, ci + 1, str(val)) for ci, val in enumerate(nrow)],
        )
    else:
        gs_retry(ws_stat_target.append_row, [str(v) for v in nrow])

    return save_s, save_t, final_guest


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
# 5. 구분된 상단 메뉴바 (일반 간소화 / 관리자 전체 분리)
# ==========================================
allowed_menus = USER_MENUS + (ADMIN_OPS_MENUS + FINANCE_MENU_LIST if is_admin_user else [])
if st.session_state["current_menu"] not in allowed_menus:
    st.session_state["current_menu"] = "🏫 반"

with safe_container(border=True, key="top_nav_box"):
    st.markdown('<div class="top-nav-marker"></div>', unsafe_allow_html=True)
    role_badge_txt = "🔐 관리자 모드" if is_admin_user else "👤 일반 사용자"
    role_cls = "role-admin" if is_admin_user else "role-user"
    st.markdown(
        f"<div class='top-brand-bar'>"
        f"<div class='top-brand-title'>🌱 {current_year} 슈팅스타 유년부</div>"
        f"<span class='role-pill {role_cls}'>{role_badge_txt}</span>"
        f"</div>",
        unsafe_allow_html=True,
    )

    # 관리자 전용 컨트롤 바 (일반사용자에게는 26년/27년 연도 바 및 동기화 바 숨김)
    if is_admin_user:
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
    for rs in range(0, len(USER_MENUS), 3):
        row_items = USER_MENUS[rs : rs + 3]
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
        st.markdown('<div class="nav-section-divider ops-div">🛠️ 관리자 운영 메뉴</div>', unsafe_allow_html=True)
        oc = st.columns(len(ADMIN_OPS_MENUS), gap="small")
        for i_o, on in enumerate(ADMIN_OPS_MENUS):
            oc[i_o].button(
                MENU_SHORT_LABELS[on],
                key=f"tom_{i_o}",
                type="primary" if st.session_state["current_menu"] == on else "secondary",
                use_container_width=True,
                on_click=switch_menu_callback,
                args=(on,),
            )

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
        f"• 시트 우측 상단 [공유]에서 서비스 계정 이메일을 편집자로 추가한 뒤 다시 불러오기를 눌러주세요."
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

    with safe_container(key="roster_filter_bar"):
        st.markdown('<span class="filter-grid-flag"></span>', unsafe_allow_html=True)
        search_query = st.text_input("🔍 이름/비고 검색", placeholder="이름, 직책, 담당반, 학교 검색")
        sel_class_view = st.selectbox(
            "반 선택",
            ["전체반"] + existing_classes_sorted,
            format_func=lambda x: "전체반" if x == "전체반" else class_display_map.get(x, x),
        )
        with safe_container(key="pc_cols_wrap"):
            pc_cols = st.selectbox("PC 열 수", [4, 5], index=0 if st.session_state["pc_grid_cols"] == 4 else 1)
            if pc_cols != st.session_state["pc_grid_cols"]:
                st.session_state["pc_grid_cols"] = pc_cols
                st.rerun()
        show_inactive_class = st.toggle("비활성 인원 표시", value=False)

    if is_admin_user:
        with st.expander("🛠️ 반편성 / 담임·보조·직책 일괄 지정 (관리자)"):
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
            with safe_container(key=f"cls_hdr_row_{current_year}_{cls_idx}"):
                st.markdown(
                    f"<div class='class-header class-hdr-with-btn'><span>{esc(cls_title)} "
                    f"<span style='font-size:0.84rem; font-weight:600;'>({cnt_lbl})</span></span></div>",
                    unsafe_allow_html=True,
                )
                st.button(
                    "✅ 출석",
                    key=f"go_att_{current_year}_{cls_idx}",
                    help=f"'{cls_title}' 출석 체크로 바로 이동",
                    on_click=switch_menu_callback,
                    args=("✅ 출석", cls_str),
                )

            # 반 상단 담임 / 보조선생님 카드
            if ext_teachers:
                with safe_container(key=f"mgrid_hr_{current_year}_{cls_idx}"):
                    st.markdown('<span class="mgrid-flag"></span>', unsafe_allow_html=True)
                    for td in ext_teachers:
                        pu = normalize_media_url(td.get("사진", ""))
                        is_sub = td.get("assigned_role") == "보조"
                        t_icon = "✝️" if td.get("role") == "pastor" else "🧑‍🏫"
                        pos_b = (
                            f"<span class='badge-pos'>{esc(td['staff_pos'])}</span>"
                            if safe_str(td.get("staff_pos", ""))
                            else ""
                        )
                        role_b = "<span class='badge-sub'>보조</span>" if is_sub else "<span class='badge-hr'>담임</span>"
                        v_cls = "is-sub" if is_sub else "is-hr"
                        av_h = (
                            f'<img src="{pu}" loading="lazy" class="mcard-av">'
                            if pu.startswith("http")
                            else f'<div class="mcard-av-icon">{t_icon}</div>'
                        )
                        with safe_container(border=True, key=f"mcard_hr_{current_year}_{cls_idx}_{td['sheet_row']}"):
                            st.markdown(
                                f"<div class='mcard-body {v_cls}'>"
                                f"<div class='mcard-av-col'>{av_h}</div>"
                                f"<div class='mcard-info'>"
                                f"<div class='mcard-name'><b>{esc(td['이름'])}</b></div>"
                                f"<div class='mcard-badges'>{role_b}{pos_b}</div>"
                                f"</div></div>",
                                unsafe_allow_html=True,
                            )
                            if st.button("✏️", key=f"bhr_{current_year}_{cls_idx}_{td['sheet_row']}", help="정보 수정"):
                                edit_student_dialog(td)

            # 반응형 인원 카드 그리드 (폴드7 접힘 2열 / 펼침 3열 / 노트북 4열 / PC 4~5열)
            with safe_container(key=f"mgrid_mb_{current_year}_{cls_idx}"):
                st.markdown('<span class="mgrid-flag"></span>', unsafe_allow_html=True)
                for _, r in group.iterrows():
                    inact = r["is_inactive"]
                    if inact:
                        icon = "🚫"
                    elif r["role"] == "pastor":
                        icon = "✝️"
                    elif r["role"] == "teacher":
                        icon = "🧑‍🏫"
                    elif r["is_new_friend"]:
                        icon = "🌱"
                    else:
                        icon = "👤"

                    pu = normalize_media_url(r.get("사진", ""))
                    av_m = (
                        f'<img src="{pu}" loading="lazy" class="mcard-av">'
                        if pu.startswith("http")
                        else f'<div class="mcard-av-icon">{icon}</div>'
                    )
                    nm_html = (
                        f"<del style='color:#888; font-weight:700;'>{esc(r['이름'])}</del>"
                        if inact
                        else f"<b>{esc(r['이름'])}</b>"
                    )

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
                    badges_wrap = f"<div class='mcard-badges'>{badges}</div>" if badges else ""

                    with safe_container(border=True, key=f"mcard_mb_{current_year}_{r['sheet_row']}"):
                        st.markdown(
                            f"<div class='mcard-body'>"
                            f"<div class='mcard-av-col'>{av_m}{under_html}</div>"
                            f"<div class='mcard-info'>"
                            f"<div class='mcard-name'>{nm_html}</div>"
                            f"{badges_wrap}"
                            f"</div></div>",
                            unsafe_allow_html=True,
                        )
                        if st.button("✏️", key=f"bd_{current_year}_{r['sheet_row']}", help="상세 및 수정"):
                            edit_student_dialog(r.to_dict())

            if not is_staff_grp:
                with st.expander(f"➕ '{cls_title}' 새친구 빠른 추가"):
                    with st.form(f"qa_{current_year}_{cls_idx}"):
                        qn, qb = st.columns([3, 2], gap="small")
                        new_n = qn.text_input("이름", placeholder="새친구 이름 입력", label_visibility="collapsed")
                        new_bd = qb.date_input(
                            "생일",
                            value=datetime.date(2020, 1, 1),
                            min_value=datetime.date(1920, 1, 1),
                            max_value=datetime.date.today(),
                            label_visibility="collapsed",
                        ).strftime("%Y-%m-%d")
                        if st.form_submit_button("등록", type="primary", use_container_width=True):
                            if not new_n.strip():
                                st.error("이름을 입력해주세요.")
                            else:
                                try:
                                    with st.spinner("등록 중..."):
                                        append_member_record(
                                            ws,
                                            headers,
                                            {"이름": new_n.strip(), "소속": cls_str, "구분": "새친구", "생년월일": new_bd},
                                        )
                                    finish_and_return(f"✅ '{new_n.strip()}' 님이 {cls_title} 새친구로 등록되었습니다.")
                                except Exception as err:
                                    st.error(f"❌ 등록 실패: {format_api_error(err)}")

elif st.session_state["current_menu"] == "✅ 출석":
    st.markdown(f"#### ✅ {current_year}년 주간 출석 체크 (반별 저장 / 전체 저장)")
    att_classes = sorted([str(c) for c in df[class_col].unique() if safe_str(c)], key=class_sort_key)
    att_map = {c: get_class_display_title(c, df, class_col) for c in att_classes}
    att_opts = ["전체보기"] + att_classes
    if st.session_state.get("att_focus_class") not in att_opts:
        st.session_state["att_focus_class"] = "전체보기"

    with st.container(border=True):
        c1, c2 = st.columns([1.6, 1.2], gap="small")
        with c1:
            sel_w_raw = st.selectbox(
                "출석 주차 / 기준일",
                extended_weeks_list,
                index=calc_current_week_num(start_date) - 1,
                format_func=lambda x: week_display_map.get(x, x),
            )
            if sel_w_raw == "✏️ 직접 입력 (새 날짜)":
                target_date = st.date_input("새로운 날짜 선택", datetime.date.today())
                sel_w = target_date.strftime("%Y-%m-%d")
            else:
                sel_w = sel_w_raw
                target_date = get_date_from_week_str(sel_w_raw)
        with c2:
            sel_class = st.selectbox(
                "반 필터 (담임선생님은 본인 반 선택)",
                att_opts,
                index=att_opts.index(st.session_state["att_focus_class"]),
                format_func=lambda x: "전체보기" if x == "전체보기" else att_map.get(x, x),
            )
            st.session_state["att_focus_class"] = sel_class
            show_inact_att = st.checkbox("👀 비활성 포함 전체명단 표시", value=False)

    # 전체 부서 기준 출석 현황 계산 (반 필터와 무관하게 반별 저장 현황 파악)
    full_att_df = df.copy() if show_inact_att else df[df.apply(lambda r: is_enrolled_at_date(r, target_date), axis=1)].copy()
    if sel_w not in full_att_df.columns:
        full_att_df[sel_w] = ""

    full_s_df = full_att_df[full_att_df["role"] == "student"]
    full_t_df = full_att_df[full_att_df["role"].isin(["teacher", "pastor"])]
    full_s_p = len(full_s_df[full_s_df[sel_w].astype(str).str.strip() == "1"])
    full_t_p = len(full_t_df[full_t_df[sel_w].astype(str).str.strip() == "1"])

    saved_guest, saved_note, saved_event = 0, "", ""
    if not df_stat.empty and "주차" in df_stat.columns:
        mt = df_stat[df_stat["주차"] == sel_w]
        if not mt.empty:
            saved_guest = parse_int_safe(mt.iloc[0].get("추가", mt.iloc[0].get("새친구추가예배", 0)))
            saved_event = safe_str(mt.iloc[0].get("행사명", ""))
            saved_note = safe_str(mt.iloc[0].get("비고", mt.iloc[0].get("내용(비고)", "")))

    # 반별 저장 현황 계산 + 원터치 반 선택 현황판
    cls_status_info = []
    done_cls_cnt = 0
    for c_item in att_classes:
        c_sub = full_att_df[full_att_df[class_col] == c_item]
        c_tot = len(c_sub)
        c_chk = len(c_sub[c_sub[sel_w].astype(str).str.strip() == "1"])
        if c_chk > 0:
            done_cls_cnt += 1
        cls_status_info.append((c_item, c_chk, c_tot))

    with st.container(border=True):
        st.caption(f"🎯 **반별 출석 현황** ({done_cls_cnt}/{len(att_classes)}개 반 체크됨 · 반 버튼을 누르면 내 반만 빠르게 체크하고 저장할 수 있습니다)")
        with safe_container(key=f"att_quick_grid_{current_year}_{sel_w}"):
            st.markdown('<span class="att-qgrid-flag"></span>', unsafe_allow_html=True)
            st.button(
                f"📋 전체 ({full_s_p + full_t_p})",
                key=f"aq_all_{current_year}_{sel_w}",
                type="primary" if sel_class == "전체보기" else "secondary",
                use_container_width=True,
                on_click=set_att_class_callback,
                args=("전체보기",),
            )
            for idx_q, (c_item, c_chk, c_tot) in enumerate(cls_status_info):
                c_short = base_class_code(c_item)
                mark = "✅" if c_chk > 0 else "⬜"
                st.button(
                    f"{mark} {c_short} ({c_chk}/{c_tot})",
                    key=f"aq_{current_year}_{sel_w}_{idx_q}",
                    type="primary" if sel_class == c_item else "secondary",
                    use_container_width=True,
                    help=att_map.get(c_item, c_item),
                    on_click=set_att_class_callback,
                    args=(c_item,),
                )

    att_df = full_att_df if sel_class == "전체보기" else full_att_df[full_att_df[class_col] == sel_class].copy()

    if sel_class == "전체보기":
        st.markdown(
            f"<div class='summary-strip'>"
            f"<div class='summary-chip'>학생 <b>{full_s_p}</b>/{len(full_s_df)}</div>"
            f"<div class='summary-chip'>교사 <b>{full_t_p}</b>/{len(full_t_df)}</div>"
            f"<div class='summary-chip'>유년부합 <b>{full_s_p + saved_guest}</b></div>"
            f"<div class='summary-chip highlight'>전체 총합 <b>{full_s_p + saved_guest + full_t_p}</b></div>"
            f"</div>",
            unsafe_allow_html=True,
        )
    else:
        sel_s_p = len(att_df[att_df[sel_w].astype(str).str.strip() == "1"])
        st.markdown(
            f"<div class='summary-strip'>"
            f"<div class='summary-chip'>{esc(base_class_code(sel_class))} 출석 <b>{sel_s_p}</b>/{len(att_df)}</div>"
            f"<div class='summary-chip'>전체 학생 <b>{full_s_p}</b>/{len(full_s_df)}</div>"
            f"<div class='summary-chip'>전체 교사 <b>{full_t_p}</b>/{len(full_t_df)}</div>"
            f"<div class='summary-chip highlight'>전체 총합 <b>{full_s_p + saved_guest + full_t_p}</b></div>"
            f"</div>",
            unsafe_allow_html=True,
        )

    with st.expander("🛠️ 추가 입력 (행사명 / 추가인원 / 비고 / 휴강)", expanded=bool(saved_event or saved_note or saved_guest)):
        e1, e2, e3 = st.columns([1, 2, 2], gap="small")
        guest_in = e1.number_input("🎉 추가 인원", min_value=0, value=saved_guest)
        event_text = e2.text_input("📢 행사명", value=saved_event, placeholder="예: 여름성경학교")
        custom_note = e3.text_input("📝 비고", value=saved_note)
        is_skip = st.toggle("⚠️ 예배 휴강(전체 결석 처리)")

    meta_changed = (guest_in != saved_guest) or (event_text != saved_event) or (custom_note != saved_note)

    # 단일 Form 안에 '반별 출석 저장' + '전체 출석 저장' 모두 제공
    with st.form(f"att_form_{current_year}_{sel_w}_{sel_class}"):
        new_att_all = {}
        new_att_by_class = {}
        cls_save_clicked = {}
        save_all_top = False

        if sel_class == "전체보기" and not is_skip:
            save_all_top = st.form_submit_button(
                "💾 전체 출석 저장 및 통계 반영 (상단)",
                type="primary",
                use_container_width=True,
            )

        if not is_skip:
            grouped = att_df.groupby(class_col)
            for grp_idx, grp_nm in enumerate(sorted(grouped.groups.keys(), key=class_sort_key)):
                g_str = str(grp_nm)
                g_short = base_class_code(g_str) or g_str
                is_sg = is_staff_group_name(g_str)
                gdf = grouped.get_group(grp_nm).copy()

                if is_sg:
                    gdf["_s"] = gdf.apply(get_teacher_sort_tuple, axis=1)
                    gdf = gdf.sort_values(by="_s")
                else:
                    gdf = gdf.sort_values(by=["이름"])

                # 특정 반 단독 선택 모드: 해당 반 담임/보조선생님도 함께 출석체크 가능
                extra_hr_rows = []
                if sel_class != "전체보기" and not is_sg:
                    in_grp_ids = set(gdf["sheet_row"].astype(int).tolist())
                    for td in get_teachers_for_class(g_str, full_att_df, class_col):
                        if int(td["sheet_row"]) not in in_grp_ids:
                            extra_hr_rows.append(td)

                grp_saved_cnt = len(gdf[gdf[sel_w].astype(str).str.strip() == "1"])
                grp_total_cnt = len(gdf)
                pill_cls = "att-cls-done" if grp_saved_cnt > 0 else "att-cls-todo"
                pill_txt = f"저장됨 {grp_saved_cnt}/{grp_total_cnt}명" if grp_saved_cnt > 0 else f"미체크 0/{grp_total_cnt}명"

                cls_att_dict = {}
                with st.container(border=True):
                    st.markdown('<div class="class-group-box"></div>', unsafe_allow_html=True)
                    st.markdown(
                        f"<div class='class-header'>"
                        f"<span>🏷️ {esc(att_map.get(g_str, g_str))}</span>"
                        f"<span class='att-cls-pill {pill_cls}'>{pill_txt}</span>"
                        f"</div>",
                        unsafe_allow_html=True,
                    )

                    with safe_container(key=f"agrid_{current_year}_{grp_idx}"):
                        st.markdown('<span class="agrid-flag"></span>', unsafe_allow_html=True)

                        # 단독 반 보기일 때 담임/보조 선생님 카드 상단 표시
                        for td in extra_hr_rows:
                            t_icon = "✝️" if td.get("role") == "pastor" else "🧑‍🏫"
                            pu = normalize_media_url(td.get("사진", ""))
                            av_t = (
                                f'<img src="{pu}" loading="lazy" class="mcard-av">'
                                if pu.startswith("http")
                                else f'<div class="mcard-av-icon">{t_icon}</div>'
                            )
                            t_role_txt = safe_str(td.get("assigned_role", "담임")) or "담임"
                            t_lbl = f"{td['이름']} ({t_role_txt})"
                            t_on = str(td.get(sel_w, "")).strip() == "1"
                            with safe_container(border=True, key=f"acard_hr_{current_year}_{td['sheet_row']}"):
                                st.markdown(f"<div class='acard-av-wrap'>{av_t}</div>", unsafe_allow_html=True)
                                val_t = st.toggle(
                                    t_lbl,
                                    value=t_on,
                                    key=f"tgl_{current_year}_{td['sheet_row']}_{sel_w}",
                                )
                                cls_att_dict[str(td["sheet_row"])] = val_t
                                new_att_all[str(td["sheet_row"])] = val_t

                        # 해당 반 소속 인원 카드
                        for _, row in gdf.iterrows():
                            inact_f = row["is_inactive"]
                            if inact_f:
                                icon = "🚫"
                            elif row["role"] == "pastor":
                                icon = "✝️"
                            elif row["role"] == "teacher":
                                icon = "🧑‍🏫"
                            elif row["is_new_friend"]:
                                icon = "🌱"
                            else:
                                icon = "👤"

                            pu = normalize_media_url(row.get("사진", ""))
                            av_a = (
                                f'<img src="{pu}" loading="lazy" class="mcard-av">'
                                if pu.startswith("http")
                                else f'<div class="mcard-av-icon">{icon}</div>'
                            )
                            under = f"<div class='photo-under-badge'>{esc(row['inactive_text'])}</div>" if inact_f else ""
                            tags = []
                            if safe_str(row.get("staff_pos", "")):
                                tags.append(safe_str(row["staff_pos"]))
                            if is_sg and safe_str(row.get("assigned_class", "")):
                                tags.append(f"{row['assigned_class']}{row['assigned_role']}")
                            tgl_lbl = f"{row['이름']} ({'·'.join(tags)})" if tags else safe_str(row["이름"])

                            with safe_container(border=True, key=f"acard_{current_year}_{row['sheet_row']}"):
                                st.markdown(f"<div class='acard-av-wrap'>{av_a}{under}</div>", unsafe_allow_html=True)
                                is_on = str(row.get(sel_w, "")).strip() == "1"
                                val_r = st.toggle(
                                    tgl_lbl,
                                    value=is_on,
                                    key=f"tgl_{current_year}_{row['sheet_row']}_{sel_w}",
                                )
                                cls_att_dict[str(row["sheet_row"])] = val_r
                                new_att_all[str(row["sheet_row"])] = val_r

                    new_att_by_class[g_str] = cls_att_dict

                    # 반별 개별 저장 버튼
                    btn_type = "primary" if sel_class != "전체보기" else "secondary"
                    cls_save_clicked[g_str] = st.form_submit_button(
                        f"💾 {g_short} 출석 저장",
                        type=btn_type,
                        use_container_width=True,
                    )

        save_all_bottom = False
        if sel_class == "전체보기" or is_skip:
            save_all_bottom = st.form_submit_button(
                "💾 전체 출석 저장 및 통계 반영",
                type="primary",
                use_container_width=True,
            )

        # 저장 버튼 분기 처리 (반별 저장 vs 전체 저장)
        clicked_cls_list = [c_k for c_k, is_clk in cls_save_clicked.items() if is_clk]
        if clicked_cls_list:
            target_cls_save = clicked_cls_list[0]
            target_cls_short = base_class_code(target_cls_save) or target_cls_save
            cls_updates = new_att_by_class.get(target_cls_save, {})
            try:
                with st.spinner(f"'{target_cls_short}' 출석 저장 및 통계 반영 중..."):
                    save_s, save_t, fin_g = save_attendance_and_update_stats(
                        ws_roster=ws,
                        ws_stat_target=ws_stat,
                        df_all=df,
                        roster_headers=headers,
                        sel_w=sel_w,
                        target_date=target_date,
                        att_updates=cls_updates,
                        is_skip=False,
                        update_meta=meta_changed,
                        guest_in=guest_in,
                        event_text=event_text,
                        custom_note=custom_note,
                    )
                cls_checked_cnt = sum(1 for v in cls_updates.values() if v)
                finish_and_return(
                    f"✅ [{sel_w}] {target_cls_short} 출석 저장 완료! "
                    f"({target_cls_short}: {cls_checked_cnt}/{len(cls_updates)}명 · 전체 학생 {save_s}명, 교사 {save_t}명)"
                )
            except Exception as err:
                st.error(f"❌ {target_cls_short} 출석 저장 실패: {format_api_error(err)}")

        elif save_all_top or save_all_bottom:
            try:
                with st.spinner("전체 출석 저장 및 통계 반영 중..."):
                    save_s, save_t, fin_g = save_attendance_and_update_stats(
                        ws_roster=ws,
                        ws_stat_target=ws_stat,
                        df_all=df,
                        roster_headers=headers,
                        sel_w=sel_w,
                        target_date=target_date,
                        att_updates=new_att_all,
                        is_skip=is_skip,
                        update_meta=True,
                        guest_in=guest_in,
                        event_text=event_text,
                        custom_note=custom_note,
                    )
                finish_and_return(
                    f"✅ [{sel_w}] 전체 출석 저장 완료! (학생 {save_s}명 + 추가 {fin_g}명, 교사 {save_t}명 = 총 {save_s + fin_g + save_t}명)"
                )
            except Exception as err:
                st.error(f"❌ 전체 출석 저장 실패: {format_api_error(err)}")

    if sel_class != "전체보기":
        st.button(
            "📋 전체 반 출석 보기",
            use_container_width=True,
            key=f"back_all_att_{current_year}",
            on_click=set_att_class_callback,
            args=("전체보기",),
        )

    # 연간 출석 현황 일괄 수정 에디터 (전체 주차 체크박스 편집)
    with st.expander("📊 연간 출석 현황 에디터 (전체 주차 일괄 수정)", expanded=False):
        annual_wcols = [
            c for c in df.columns
            if str(c).endswith("주") or re.match(r"^\d{4}-\d{2}-\d{2}$", str(c))
        ]
        if annual_wcols:
            base_ann = df.copy() if show_inact_att else df[~df["is_inactive"]].copy()
            if sel_class != "전체보기":
                base_ann = base_ann[base_ann[class_col] == sel_class]
            ann_df = base_ann[[class_col, "이름", "구분", "sheet_row"] + annual_wcols].copy().reset_index(drop=True)
            for wc in annual_wcols:
                ann_df[wc] = ann_df[wc].apply(lambda x: str(x).strip() == "1")

            edited_ann = st.data_editor(
                ann_df,
                hide_index=True,
                use_container_width=True,
                disabled=[class_col, "이름", "구분", "sheet_row"],
                column_config={wc: st.column_config.CheckboxColumn(wc) for wc in annual_wcols},
                key=f"annual_ed_{current_year}_{sel_class}_{show_inact_att}",
            )
            if st.button("📝 연간 출석 수정사항 서버에 반영", type="primary", use_container_width=True):
                try:
                    with st.spinner("연간 출석 동기화 중..."):
                        ah = safe_get_headers(ws, headers)
                        upd_cells = []
                        for r_i in range(len(ann_df)):
                            s_row = int(ann_df.iloc[r_i]["sheet_row"])
                            for wc in annual_wcols:
                                if bool(ann_df.iloc[r_i][wc]) != bool(edited_ann.iloc[r_i][wc]) and wc in ah:
                                    upd_cells.append(
                                        gspread.Cell(s_row, ah.index(wc) + 1, "1" if bool(edited_ann.iloc[r_i][wc]) else "")
                                    )
                        if upd_cells:
                            chunked_update(ws, upd_cells)
                            finish_and_return(f"✅ 연간 출석 {len(upd_cells)}건 반영 완료!")
                        else:
                            st.info("변경된 출석 항목이 없습니다.")
                except Exception as err:
                    st.error(f"❌ 반영 실패: {format_api_error(err)}")
        else:
            st.info("아직 기록된 출석 주차 열이 없습니다.")

elif st.session_state["current_menu"] == "📋 교적부 관리" and is_admin_user:
    st.markdown(f"#### 📋 {current_year}년 교적부 통합 관리")

    # 세부 현황 대시보드 (이사 / 졸업 / 안나옴 / 타교회 / 기타 개별 집계)
    st.markdown(
        f"<div class='summary-strip'>"
        f"<div class='summary-chip'>학생 <b>{st_count + new_count}</b> <span style='font-size:0.75rem;color:#64748b;'>(일반{st_count}/새{new_count})</span></div>"
        f"<div class='summary-chip'>사역자 <b>{tc_count + ps_count}</b> <span style='font-size:0.75rem;color:#64748b;'>(교사{tc_count}/교역{ps_count})</span></div>"
        f"<div class='summary-chip'>비활성 <b>{total_inact}</b> <span style='font-size:0.72rem;color:#64748b;'>(이사{mv_count}/졸업{gr_count}/안나옴{no_show_count}/타교회{other_ch_count}/기타{etc_inact_count})</span></div>"
        f"<div class='summary-chip highlight'>활동총합 <b>{active_sum_calc}</b></div>"
        f"</div>",
        unsafe_allow_html=True,
    )

    m_sub = render_sub_radio("m_sub", ["👀 전체보기", "📝 수정/비활성", "➕ 인원추가"])

    if m_sub == "👀 전체보기":
        pc1, pc2 = st.columns([1.8, 1.5], gap="small")
        priv_on = pc1.toggle(
            "🔐 개인정보 보호 (생년월일·부모·연락처·주소 마스킹)",
            value=st.session_state["privacy_mode"],
            key="priv_mode_toggle",
        )
        st.session_state["privacy_mode"] = priv_on

        mcnt = int((df["사진"].apply(lambda x: safe_str(x).startswith("http"))).sum())
        with pc2:
            with st.expander(f"🖼️ 기존 사진 연결 ({mcnt}/{len(df)}명)", expanded=False):
                if st.button("💾 연결된 사진 URL 시트에 반영", use_container_width=True, type="primary"):
                    try:
                        with st.spinner("저장 중..."):
                            ah = ensure_roster_columns(ws, safe_get_headers(ws, headers), ["사진"])
                            pi = ah.index("사진") + 1
                            cells_p = [
                                gspread.Cell(int(r["sheet_row"]), pi, safe_str(r.get("사진", "")))
                                for _, r in df.iterrows()
                                if safe_str(r.get("사진", "")).startswith("http")
                            ]
                            chunked_update(ws, cells_p)
                        finish_and_return(f"✅ {len(cells_p)}명의 사진 URL을 시트에 반영했습니다.")
                    except Exception as err:
                        st.error(f"❌ 실패: {format_api_error(err)}")

        df_disp = df[available_cols].copy()
        if priv_on:
            for c_priv in ["생년월일", "부모(아빠/엄마)", "연락처", "주소"]:
                if c_priv in df_disp.columns:
                    df_disp[c_priv] = df_disp[c_priv].apply(lambda x: "🔒 [보호됨]" if safe_str(x) else "")

        st.dataframe(df_disp, use_container_width=True, hide_index=True)
        st.download_button(
            "📥 교적부 CSV 다운로드",
            data=df_disp.to_csv(index=False).encode("utf-8-sig"),
            file_name=f"{current_year}_교적부.csv",
            mime="text/csv",
            use_container_width=True,
        )

    elif m_sub == "📝 수정/비활성":
        st.caption("수정하거나 비활성화할 인원을 선택한 뒤 아래 버튼을 누르면 수정 팝업이 열립니다.")
        search_list = ["인원 선택"] + df.apply(
            lambda r: f"{safe_str(r['이름'])} | {safe_str(r.get(class_col, ''))} ({get_gubun_value(r)})",
            axis=1,
        ).tolist()
        sel_m_idx = st.selectbox(
            "수정/비활성 대상 선택",
            range(len(search_list)),
            format_func=lambda x: search_list[x],
            key="roster_quick_edit_sel",
        )
        if sel_m_idx > 0:
            target_row_dict = df.iloc[sel_m_idx - 1].to_dict()
            if st.button(f"✏️ '{target_row_dict['이름']}' 상세/수정 팝업 열기", type="primary", use_container_width=True):
                edit_student_dialog(target_row_dict)

    elif m_sub == "➕ 인원추가":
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

elif st.session_state["current_menu"] == "🌱 새친구" and is_admin_user:
    st.markdown(f"#### 🌱 {current_year}년 새친구 명단")
    news = df[df["is_new_friend"] & (~df["is_inactive"])].copy()
    if not news.empty:
        st.caption(f"현재 활동 중인 새친구: 총 **{len(news)}명**")
        st.dataframe(news[available_cols], use_container_width=True, hide_index=True)
        st.download_button(
            "📥 새친구 명단 CSV 다운로드",
            data=news[available_cols].to_csv(index=False).encode("utf-8-sig"),
            file_name=f"{current_year}_새친구명단.csv",
            mime="text/csv",
            use_container_width=True,
        )
    else:
        st.info("등록된 새친구가 없습니다.")

elif st.session_state["current_menu"] == "🎂 생일":
    st.markdown(f"#### 🎂 {current_year}년 월별 생일 명단")
    b_map = {i: [] for i in range(1, 13)}
    for _, r in df[~df["is_inactive"]].iterrows():
        md = parse_birth_month_day(r.get("생년월일", ""))
        if md:
            m, d = md
            if r["role"] in ("teacher", "pastor"):
                ctag_parts = [
                    x for x in [
                        safe_str(r["staff_pos"]),
                        f"{r['assigned_class']}{r['assigned_role']}" if safe_str(r["assigned_class"]) else "",
                    ] if x
                ]
                ctag = " ".join(ctag_parts) or base_class_code(r[class_col])
            else:
                ctag = base_class_code(r[class_col])
            b_map[m].append({"name": r["이름"], "class": ctag, "day": d, "role": r["role"]})

    cm = datetime.date.today().month
    for ri in range(4):
        cols = st.columns(3, gap="small")
        for ci in range(3):
            m = ri * 3 + ci + 1
            with cols[ci]:
                with st.container(border=True):
                    bdg = (
                        " <span style='font-size:0.74rem; background:#dbeafe; color:#1d4ed8; padding:2px 6px; border-radius:999px;'>이번 달</span>"
                        if m == cm
                        else ""
                    )
                    st.markdown(f"<h5 style='color:#0366d6; margin:0 0 6px;'>📅 {m}월{bdg}</h5>", unsafe_allow_html=True)
                    if b_map[m]:
                        for p in sorted(b_map[m], key=lambda x: x["day"]):
                            if p["role"] == "pastor":
                                nd = f"<span style='color:#2E7D32;'>✝️ <b>{esc(p['name'])}</b></span>"
                            elif p["role"] == "teacher":
                                nd = f"<span style='color:#E91E63;'>🧑‍🏫 <b>{esc(p['name'])}</b></span>"
                            else:
                                nd = f"<span>🎈 <b>{esc(p['name'])}</b></span>"
                            st.markdown(
                                f"<div style='display:flex; justify-content:space-between; margin-bottom:4px; border-bottom:1px dashed #eef2f6; padding-bottom:2px;'>"
                                f"<span>{nd} <span style='font-size:0.8rem; color:gray;'>({esc(p['class'])})</span></span>"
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
        df_p_calc = df_p_calc.sort_values(by=["날짜_sort", "sheet_row"]).reset_index(drop=True)

        cmap = {}
        for _, rm in df.iterrows():
            nm_key = safe_str(rm["이름"]).replace(" ", "")
            if rm["role"] in ("teacher", "pastor"):
                lbl_parts = [
                    x for x in [
                        safe_str(rm["staff_pos"]),
                        f"{rm['assigned_class']}{rm['assigned_role']}" if safe_str(rm["assigned_class"]) else "",
                    ] if x
                ]
                cmap[nm_key] = " ".join(lbl_parts) or safe_str(rm[class_col])
            else:
                cmap[nm_key] = safe_str(rm[class_col])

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
                            st.markdown(
                                f"**{dt}** · {esc(rp['이름'])} <span style='font-size:0.8rem; color:gray;'>({esc(rp['반'])})</span>",
                                unsafe_allow_html=True,
                            )
    else:
        st.info("등록된 기도순서 일정이 없습니다.")

    st.divider()
    p_sub = render_sub_radio("p_sub", ["👀 보기", "➕ 등록", "📝 수정", "🚨 삭제"])

    if p_sub == "👀 보기" and not df_p_calc.empty:
        st.dataframe(df_p_calc[["날짜", "이름", "반", "비고"]], use_container_width=True, hide_index=True)

    elif p_sub == "➕ 등록":
        if not df_p_calc.empty:
            with st.expander("📋 최근 등록된 기도순서 보기 (작성 참고)", expanded=False):
                st.dataframe(df_p_calc[["날짜", "이름", "반", "비고"]].tail(5), use_container_width=True, hide_index=True)
        with st.form(f"add_p_{current_year}"):
            pd_in = st.date_input("기도 일자", datetime.date.today()).strftime("%Y-%m-%d")
            names = sorted(list(df["이름"].dropna().unique()))
            pn_in = st.selectbox("기도자 선택", names) if names else st.text_input("기도자 이름")
            pm_in = st.text_input("비고")
            if st.form_submit_button("💾 저장 (날짜순 정렬)", type="primary", use_container_width=True):
                try:
                    with st.spinner("저장 및 정렬 중..."):
                        gs_retry(ws_p.append_row, [str(len(df_p) + 1), pd_in, pn_in, pm_in.strip()])
                        sync_sheet_sorted_by_date(ws_p, min_cols=4)
                    finish_and_return("✅ 기도순서 기록 완료!", "p_sub", "👀 보기")
                except Exception as err:
                    st.error(f"❌ 저장 실패: {format_api_error(err)}")

    elif p_sub == "📝 수정" and not df_p_calc.empty:
        opts = ["선택"] + df_p_calc.apply(lambda r: f"[{r.get('날짜', '')}] {r.get('이름', '')}", axis=1).tolist()
        si = st.selectbox("수정 대상", range(len(opts)), format_func=lambda x: opts[x])
        if si > 0:
            tp = df_p_calc.iloc[si - 1]
            with st.form(f"ed_p_{tp['sheet_row']}"):
                ed = st.date_input("일자", parse_date_safe(tp.get("날짜", ""))).strftime("%Y-%m-%d")
                en = st.text_input("기도자", value=safe_str(tp.get("이름", "")))
                em = st.text_input("비고", value=safe_str(tp.get("비고", "")))
                if st.form_submit_button("💾 수정 (날짜순 정렬)", type="primary", use_container_width=True):
                    try:
                        with st.spinner("수정 중..."):
                            ri = int(tp["sheet_row"])
                            chunked_update(
                                ws_p,
                                [gspread.Cell(ri, 2, ed), gspread.Cell(ri, 3, en.strip()), gspread.Cell(ri, 4, em.strip())],
                            )
                            sync_sheet_sorted_by_date(ws_p, min_cols=4)
                        finish_and_return("✅ 기도순서 수정 완료!", "p_sub", "👀 보기")
                    except Exception as err:
                        st.error(f"❌ 수정 실패: {format_api_error(err)}")

    elif p_sub == "🚨 삭제" and not df_p_calc.empty:
        opts = ["선택"] + df_p_calc.apply(lambda r: f"[{r.get('날짜', '')}] {r.get('이름', '')}", axis=1).tolist()
        si = st.selectbox("삭제 대상", range(len(opts)), format_func=lambda x: opts[x], key="del_p")
        if st.button("🚨 삭제 실행", type="primary", use_container_width=True) and si > 0:
            try:
                with st.spinner("삭제 중..."):
                    gs_retry(ws_p.delete_rows, int(df_p_calc.iloc[si - 1]["sheet_row"]))
                    sync_sheet_sorted_by_date(ws_p, min_cols=4)
                finish_and_return("✅ 기도순서 삭제 완료!", "p_sub", "👀 보기")
            except Exception as err:
                st.error(f"❌ 삭제 실패: {format_api_error(err)}")

elif st.session_state["current_menu"] == "📝 주보":
    st.markdown(f"#### 📝 {current_year}년 주보 조회 및 등록/수정")
    wc = st.selectbox(
        "주보 주차 선택",
        list(range(1, 53)),
        index=max(0, min(51, int(st.session_state["selected_bulletin_week"]) - 1)),
        format_func=lambda w: f"{w}주 ({(start_date + datetime.timedelta(days=(w - 1) * 7)).strftime('%Y-%m-%d')})",
    )
    st.session_state["selected_bulletin_week"] = wc
    w_str = f"{wc}주"
    d_str = (start_date + datetime.timedelta(days=(wc - 1) * 7)).strftime("%Y-%m-%d")

    ex_b = df_b[df_b["주차"] == w_str] if not df_b.empty and "주차" in df_b.columns else pd.DataFrame()
    old1 = safe_str(ex_b.iloc[0].get("주보이미지1", "")) if not ex_b.empty else ""
    old2 = safe_str(ex_b.iloc[0].get("주보이미지2", "")) if not ex_b.empty else ""
    oldm = safe_str(ex_b.iloc[0].get("비고", "")) if not ex_b.empty else ""

    bv, be = st.columns([1.2, 1], gap="medium")
    with bv:
        with st.container(border=True):
            st.markdown(f"##### 👀 {w_str} ({d_str}) 주보 보기")
            if oldm:
                st.info(f"📝 비고: {oldm}")
            t1, t2 = st.tabs(["앞면 (1쪽)", "뒷면 (2쪽)"])
            for tb, u, lb in [(t1, old1, "앞면"), (t2, old2, "뒷면")]:
                with tb:
                    cu = normalize_media_url(u)
                    if cu.startswith("http"):
                        st.markdown(
                            f"<a href='{cu}' target='_blank'>"
                            f"<img src='{cu}' class='media-thumb' style='max-height:60vh; margin:auto; display:block;'></a>",
                            unsafe_allow_html=True,
                        )
                    else:
                        st.caption(f"등록된 {lb} 이미지가 없습니다.")

    with be:
        with st.container(border=True):
            st.markdown(f"##### ✏️ {w_str} 주보 등록 / 수정")
            k1 = f"b1_{current_year}_{w_str}"
            k2 = f"b2_{current_year}_{w_str}"
            sb1 = photo_picker_stable("📎 앞면 사진 선택 (1쪽)", "앞면 촬영", k1)
            sb2 = photo_picker_stable("📎 뒷면 사진 선택 (2쪽)", "뒷면 촬영", k2)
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
                                chunked_update(
                                    ws_b,
                                    [
                                        gspread.Cell(ri, 3, u1),
                                        gspread.Cell(ri, 4, u2),
                                        gspread.Cell(ri, 5, mi.strip()),
                                        gspread.Cell(ri, 6, now_s),
                                    ],
                                )
                            else:
                                gs_retry(ws_b.append_row, [w_str, d_str, u1, u2, mi.strip(), now_s])
                        finish_and_return(f"✅ {w_str} 주보 저장 완료!", reset_media_keys=[k1, k2])
                    except Exception as err:
                        st.error(f"❌ 저장 실패: {format_api_error(err)}")

            if not ex_b.empty and st.button("🗑️ 이 주차 주보 삭제", use_container_width=True, key=f"delb_{w_str}"):
                try:
                    gs_retry(ws_b.delete_rows, int(ex_b.iloc[0]["sheet_row"]))
                    finish_and_return(f"🗑️ {w_str} 주보 삭제 완료!")
                except Exception as err:
                    st.error(f"❌ 삭제 실패: {format_api_error(err)}")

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
                data=build_event_a4_html(
                    sorted_act, f"{current_year}년 슈팅스타 유년부 행사 기록 보고서", get_pu, True
                ).encode("utf-8"),
                file_name=f"{current_year}_행사기록_A4보고서.html",
                mime="text/html",
                use_container_width=True,
                type="primary",
            )

            for idx_r, row in sorted_act.iterrows():
                ed = safe_str(row.get("날짜", ""))
                en = safe_str(row.get("활동명", ""))
                with st.expander(f"📅 {ed} | {en}"):
                    if safe_str(row.get("세부내용", "")):
                        st.write(f"**내용**: {safe_str(row.get('세부내용', ''))}")
                    if safe_str(row.get("공지사항", "")):
                        st.markdown(
                            f"<span style='color:#d32f2f; font-weight:700;'>공지:</span> {esc(row.get('공지사항', ''))}",
                            unsafe_allow_html=True,
                        )
                    urls = [get_pu(row, i) for i in range(1, 16) if get_pu(row, i).startswith("http")]
                    if urls:
                        imgs, vids = [], []
                        for u in urls:
                            cu = normalize_media_url(u)
                            if is_video_url(u):
                                mi = re.search(r"/d/([a-zA-Z0-9_-]+)", cu) or re.search(r"id=([a-zA-Z0-9_-]+)", cu)
                                if mi:
                                    vids.append(
                                        f'<div class="video-box"><iframe src="https://drive.google.com/file/d/{mi.group(1)}/preview" allow="autoplay"></iframe></div>'
                                    )
                                else:
                                    vids.append(
                                        f'<div class="video-box"><video src="{cu}" controls playsinline preload="metadata"></video></div>'
                                    )
                            else:
                                imgs.append(
                                    f'<a href="{cu}" target="_blank" class="event-photo-tile"><img src="{cu}" loading="lazy"></a>'
                                )
                        out_html = (f'<div class="event-photo-grid">{"".join(imgs)}</div>' if imgs else "") + "".join(vids)
                        st.markdown(out_html, unsafe_allow_html=True)

                    sfn = re.sub(r"[^a-zA-Z0-9ㄱ-ㅣ가-힣_-]", "_", f"{ed}_{en}") or f"event_{idx_r + 1}"
                    st.download_button(
                        "🖨️ 이 행사만 A4 보고서 저장 (HTML)",
                        data=build_event_a4_html(sorted_act.iloc[[idx_r]], f"{ed} {en}", get_pu, False).encode("utf-8"),
                        file_name=f"{sfn}.html",
                        mime="text/html",
                        key=f"dls_{row['sheet_row']}",
                        use_container_width=True,
                    )
        else:
            st.info("등록된 행사 기록이 없습니다.")

    elif e_sub == "➕ 등록":
        if not sorted_act.empty:
            with st.expander("📋 기존 등록된 행사 보기 (작성 기준 참고)", expanded=False):
                for _, r_prev in sorted_act.tail(5).iterrows():
                    st.markdown(
                        f"- **{safe_str(r_prev.get('날짜', ''))}** | {safe_str(r_prev.get('활동명', ''))} : "
                        f"{safe_str(r_prev.get('세부내용', ''))[:80]}"
                    )

        ek = f"ne_{current_year}"
        s_med = photo_picker_stable("📎 사진/동영상 선택 (최대 15개)", "행사 사진 촬영 (1장 추가)", ek, multiple=True)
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
                        with st.spinner("저장 및 미디어 업로드 중..."):
                            urls = [""] * 15
                            for i, f in enumerate(s_med[:15]):
                                urls[i] = upload_staged_media(f, at)
                            ah = safe_get_headers(ws_act, list(df_act.columns) if not df_act.empty else [])
                            ah = ensure_roster_columns(ws_act, ah, [f"사진{k}" for k in range(1, 16)])
                            hm = {h: i for i, h in enumerate(ah)}
                            nr = [""] * len(ah)
                            for k, v in [
                                ("날짜", ad.strftime("%Y-%m-%d")),
                                ("활동명", at.strip()),
                                ("세부내용", ac),
                                ("공지사항", an),
                                ("등록일", str(datetime.datetime.now())),
                            ]:
                                if k in hm:
                                    nr[hm[k]] = v
                            for k in range(1, 16):
                                if f"사진{k}" in hm:
                                    nr[hm[f"사진{k}"]] = urls[k - 1]
                            gs_retry(ws_act.append_row, nr)
                        finish_and_return(f"✅ '{at.strip()}' 행사 등록 완료!", "e_sub", "📂 보기 및 PDF", reset_media_keys=ek)
                    except Exception as err:
                        st.error(f"❌ 행사 저장 실패: {format_api_error(err)}")

    elif e_sub == "📝 수정" and not sorted_act.empty:
        se = st.selectbox("수정할 행사 (1월→12월 순)", ["선택"] + sorted_act["sheet_row"].tolist(), format_func=fmt_ev)
        if se != "선택":
            rid = int(se)
            te = df_act[df_act["sheet_row"] == rid].iloc[0]
            ex_u = [get_pu(te, i) for i in range(1, 16)]

            ek = f"ee_{current_year}_{rid}"
            s_add = photo_picker_stable("📎 사진/영상 추가 (빈 슬롯에 자동 추가)", "행사 사진 추가 촬영", ek, multiple=True)

            with st.form(f"eef_{rid}"):
                ed = st.date_input("날짜", value=parse_date_safe(te.get("날짜", "")))
                et = st.text_input("행사명", value=safe_str(te.get("활동명", "")))
                ec = st.text_area("내용", value=safe_str(te.get("세부내용", "")))
                en = st.text_input("공지사항", value=safe_str(te.get("공지사항", "")))

                dflags = [False] * 15
                rep_files = [None] * 15
                reg_i = [i for i, u in enumerate(ex_u) if u.startswith("http")]
                if reg_i:
                    with st.expander(f"🖼️ 기존 첨부 사진 개별 관리 ({len(reg_i)}개 — 개별 삭제/교체)", expanded=False):
                        for i in reg_i:
                            p1, p2, p3 = st.columns([1.1, 1.1, 2.2], gap="small")
                            if not is_video_url(ex_u[i]):
                                p1.markdown(
                                    f"<img src='{normalize_media_url(ex_u[i])}' style='width:100%; max-height:60px; object-fit:cover; border-radius:6px;'>",
                                    unsafe_allow_html=True,
                                )
                            else:
                                p1.caption("🎬 동영상")
                            dflags[i] = p2.checkbox(f"{i + 1}번 삭제", key=f"dem_{rid}_{i}")
                            rep_files[i] = p3.file_uploader(
                                f"{i + 1}번 교체",
                                type=None,
                                key=f"rep_{rid}_{i}",
                                label_visibility="collapsed",
                            )

                if st.form_submit_button("📝 행사 수정 저장", type="primary", use_container_width=True):
                    try:
                        with st.spinner("수정 내용 저장 중..."):
                            fu = list(ex_u)
                            for i in range(15):
                                if rep_files[i] is not None:
                                    up_rep = upload_raw_file(rep_files[i], et)
                                    if up_rep:
                                        fu[i] = up_rep
                                elif dflags[i]:
                                    fu[i] = ""
                            if s_add:
                                empty_slots = [i for i, u in enumerate(fu) if not u.startswith("http")]
                                for f_item, slot_i in zip(s_add, empty_slots):
                                    up_u = upload_staged_media(f_item, et)
                                    if up_u:
                                        fu[slot_i] = up_u

                            ah = ensure_roster_columns(
                                ws_act,
                                safe_get_headers(ws_act, list(df_act.columns)),
                                [f"사진{k}" for k in range(1, 16)],
                            )
                            um = {
                                "날짜": ed.strftime("%Y-%m-%d"),
                                "활동명": et.strip(),
                                "세부내용": ec,
                                "공지사항": en,
                            }
                            for k in range(1, 16):
                                um[f"사진{k}"] = fu[k - 1]
                            cells = [gspread.Cell(rid, ah.index(k) + 1, str(v)) for k, v in um.items() if k in ah]
                            if cells:
                                chunked_update(ws_act, cells)
                        finish_and_return(f"✅ '{et}' 행사 수정 완료!", "e_sub", "📂 보기 및 PDF", reset_media_keys=ek)
                    except Exception as err:
                        st.error(f"❌ 수정 실패: {format_api_error(err)}")

    elif e_sub == "🚨 삭제" and not sorted_act.empty:
        sd = st.selectbox("삭제할 행사 (1월→12월 순)", ["선택"] + sorted_act["sheet_row"].tolist(), format_func=fmt_ev, key="del_e")
        if st.button("🚨 삭제 실행", type="primary", use_container_width=True) and sd != "선택":
            try:
                gs_retry(ws_act.delete_rows, int(sd))
                finish_and_return("✅ 행사 삭제 완료!", "e_sub", "📂 보기 및 PDF")
            except Exception as err:
                st.error(f"❌ 삭제 실패: {format_api_error(err)}")

elif st.session_state["current_menu"] == "📊 통계" and is_admin_user:
    st.markdown(f"#### 📊 {current_year}년 통계 및 누적 출석")
    st.markdown(
        f"<div class='summary-strip'>"
        f"<div class='summary-chip'>재적학생 <b>{st_count + new_count}</b></div>"
        f"<div class='summary-chip'>교사·교역 <b>{tc_count + ps_count}</b></div>"
        f"<div class='summary-chip'>비활성 <b>{total_inact}</b></div>"
        f"<div class='summary-chip highlight'>활동총합 <b>{active_sum_calc}</b></div>"
        f"</div>",
        unsafe_allow_html=True,
    )

    st.markdown("##### 📅 주차별 출석 통계")
    if not df_stat.empty and "주차" in df_stat.columns:
        sc = df_stat.copy()
        sc["주차표시"] = sc["주차"].apply(format_week_display)
        sc["sd"] = sc["주차"].apply(get_date_from_week_str)
        sc = sc.sort_values(by="sd", ascending=False).drop(columns=["sd"])
        sc = sc.rename(
            columns={
                "학생재적": "유년부 재적",
                "학생출석": "유년부 출석",
                "출석": "유년부 출석",
                "새친구추가예배": "추가",
                "총합계": "총합",
                "유년부합계": "유년부 합계",
                "추가입력(비고)": "비고",
                "내용(비고)": "행사명",
            }
        )
        sc.columns = [str(c).strip() for c in sc.columns]
        sc = sc.loc[:, ~sc.columns.duplicated()]
        for c in ["유년부 재적", "유년부 출석", "추가", "유년부 합계", "교사재적", "교사출석", "총합"]:
            if c in sc.columns:
                sc[c] = sc[c].apply(parse_int_safe).astype(int)

        pref = [
            "주차표시", "주차", "행사명", "유년부 재적", "유년부 출석", "추가",
            "유년부 합계", "교사재적", "교사출석", "총합", "비고", "업데이트일시",
        ]
        disp = sc[[c for c in pref if c in sc.columns] + [c for c in sc.columns if c not in pref and c != "sheet_row"]]

        def _style_stat_row(r):
            if parse_int_safe(r.get("유년부 출석", -1)) == 0:
                return ["background-color:#ffebee; color:#d32f2f; font-weight:bold;"] * len(r)
            return [
                "background-color:#e3f2fd; color:#0366d6; font-weight:800;" if c in ("유년부 합계", "총합") else ""
                for c in r.index
            ]

        st.dataframe(disp.style.apply(_style_stat_row, axis=1), use_container_width=True, hide_index=True)
        st.download_button(
            "📥 주차별 통계 CSV 다운로드",
            data=disp.to_csv(index=False).encode("utf-8-sig"),
            file_name=f"{current_year}_주차별통계.csv",
            mime="text/csv",
            use_container_width=True,
        )
    else:
        st.info("기록된 주차별 통계가 없습니다.")

    st.divider()
    st.markdown("##### 👤 개인별 누적 출석")
    include_inact_stat = st.checkbox("비활성 인원 누적 출석 포함", value=False)
    rdf = df.copy() if include_inact_stat else df[~df["is_inactive"]].copy()
    wcols = [c for c in rdf.columns if str(c).endswith("주") or re.match(r"^\d{4}-\d{2}-\d{2}$", str(c))]
    rdf["출석수"] = rdf[wcols].apply(lambda x: x.astype(str).str.strip().eq("1").sum(), axis=1) if wcols else 0

    stop = rdf[(rdf["role"] == "student") & (rdf["출석수"] > 0)]
    if not stop.empty:
        medals = ["🥇", "🥈", "🥉"]
        lines = []
        for i, s in enumerate(sorted(stop["출석수"].unique(), reverse=True)[:3]):
            nm_joined = ", ".join(stop[stop["출석수"] == s]["이름"].tolist())
            lines.append(f"<div style='margin-bottom:3px;'>{medals[i]} <b>{s}회</b> : {esc(nm_joined)}</div>")
        st.markdown(
            "<div style='background:#f1f8ff; padding:10px 12px; border-radius:10px; margin-bottom:10px;'>"
            "<div style='color:#0366d6; font-weight:800; margin-bottom:4px;'>🏆 학생 출석 TOP 3</div>"
            + "".join(lines)
            + "</div>",
            unsafe_allow_html=True,
        )

    ctbl = rdf[[class_col, "이름", "구분", "출석수"]].sort_values(by=["출석수", "이름"], ascending=[False, True])
    st.dataframe(ctbl, use_container_width=True, hide_index=True)
    st.download_button(
        "📥 개인별 누적 출석 CSV 다운로드",
        data=ctbl.to_csv(index=False).encode("utf-8-sig"),
        file_name=f"{current_year}_개인별누적출석.csv",
        mime="text/csv",
        use_container_width=True,
    )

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
        m_cost = rc[rc["dt"].dt.date >= ms]["cn"].sum()
        t_cost = rc["cn"].sum()
        st.markdown(
            f"<div class='summary-strip'>"
            f"<div class='summary-chip'>{ms.month}월 집행액 <b>{format_won(m_cost)}</b></div>"
            f"<div class='summary-chip highlight'>누적 집행액 <b>{format_won(t_cost)}</b></div>"
            f"</div>",
            unsafe_allow_html=True,
        )

    r_sub = render_sub_radio("rcpt_sub", ["👀 조회", "➕ 등록", "📝 수정", "🚨 삭제"])

    if r_sub == "👀 조회":
        if not rc.empty:
            sc1, sc2 = st.columns([2, 1.4], gap="small")
            sdir = sc1.radio("정렬", ["🔼 날짜순 (오래된순)", "🔽 최신 날짜순"], horizontal=True, label_visibility="collapsed", key="rsort")
            if sc2.button("🔄 시트 날짜순 정리", use_container_width=True):
                try:
                    with st.spinner("구글 시트를 날짜순으로 정렬 중..."):
                        sync_sheet_sorted_by_date(ws_r, min_cols=7)
                    finish_and_return("✅ 영수증 시트를 날짜순으로 정렬했습니다!", "rcpt_sub", "👀 조회")
                except Exception as err:
                    st.error(f"❌ 정렬 실패: {format_api_error(err)}")

            vd = rc["dt"].dropna()
            min_d = vd.min().date() if not vd.empty else datetime.date.today()
            max_d = vd.max().date() if not vd.empty else datetime.date.today()

            f1, f2 = st.columns([1.3, 1.2], gap="small")
            dr = f1.date_input("조회 기간", value=(min_d, max_d), key=f"rdr_{current_year}")
            kw = f2.text_input("구매처/내용/비고 검색", placeholder="검색어 입력", key=f"rkw_{current_year}")
            if isinstance(dr, (list, tuple)) and len(dr) == 2:
                sd, ed = dr[0], dr[1]
            elif isinstance(dr, (list, tuple)) and len(dr) == 1:
                sd = ed = dr[0]
            else:
                sd, ed = min_d, max_d

            fr = rc[rc["dt"].isna() | ((rc["dt"].dt.date >= sd) & (rc["dt"].dt.date <= ed))].copy()
            if kw.strip():
                k = kw.strip()
                fr = fr[
                    fr["구매처"].astype(str).str.contains(k, case=False, na=False)
                    | fr["내용"].astype(str).str.contains(k, case=False, na=False)
                    | fr["비고"].astype(str).str.contains(k, case=False, na=False)
                ]

            asc = sdir == "🔼 날짜순 (오래된순)"
            ds = fr.sort_values(by=["ds", "sheet_row"], ascending=[asc, asc]).copy()
            if not ds.empty:
                ds["번호"] = range(1, len(ds) + 1)
                ds["비용표시"] = ds["cn"].apply(format_won)
                disp = ds[["번호", "날짜", "구매처", "내용", "비용표시", "비고"]].rename(columns={"비용표시": "비용"})
                st.caption(f"조회 건수: {len(ds)}건 / 기간 합계: **{format_won(ds['cn'].sum())}**")
                st.dataframe(disp, use_container_width=True, hide_index=True)

                if "영수증사진" in ds.columns:
                    rimgs = ds[ds["영수증사진"].apply(lambda x: normalize_media_url(x).startswith("http"))]
                    if not rimgs.empty:
                        with st.expander(f"🖼️ 첨부된 영수증 사진 보기 ({len(rimgs)}장)", expanded=False):
                            for _, rr in rimgs.iterrows():
                                ru = normalize_media_url(rr.get("영수증사진", ""))
                                st.markdown(
                                    f"**[{rr['번호']}] {safe_str(rr.get('날짜', ''))} · {safe_str(rr.get('구매처', ''))} ({format_won(rr['cn'])})**"
                                )
                                st.markdown(
                                    f"<a href='{ru}' target='_blank'><img src='{ru}' class='media-thumb' style='max-height:260px; margin-bottom:8px;'></a>",
                                    unsafe_allow_html=True,
                                )

                # 월별 집행 요약 보기
                with st.expander("📅 월별 집행 요약 보기", expanded=False):
                    m_df = rc.dropna(subset=["dt"]).copy()
                    if not m_df.empty:
                        m_df["집행월"] = m_df["dt"].dt.strftime("%Y-%m")
                        m_sum = m_df.groupby("집행월")["cn"].sum().reset_index().sort_values(by="집행월")
                        m_sum.columns = ["결산 월", "집행 금액"]
                        m_sum["집행 금액"] = m_sum["집행 금액"].apply(format_won)
                        st.dataframe(m_sum, use_container_width=True, hide_index=True)

                rep = fr.sort_values(by=["ds", "sheet_row"])
                rows_html = "".join(
                    [
                        f"<tr><td class='c'>{i}</td><td class='c'>{esc(rr.get('날짜', ''))}</td>"
                        f"<td class='c'>{esc(rr.get('구매처', ''))}</td><td>{esc(rr.get('내용', ''))}</td>"
                        f"<td class='r'>{int(rr['cn']):,}</td><td>{esc(rr.get('비고', ''))}</td></tr>"
                        for i, (_, rr) in enumerate(rep.iterrows(), start=1)
                    ]
                )
                imgs_html = "".join(
                    [
                        f"<div class='rb'><strong>[No.{i}] {esc(rr.get('날짜', ''))} - {esc(rr.get('구매처', ''))} ({int(rr['cn']):,}원)</strong><br>"
                        f"<small>{esc(rr.get('내용', ''))} | {esc(rr.get('비고', ''))}</small>"
                        f"<img src='{normalize_media_url(rr.get('영수증사진', ''))}' alt='영수증'></div>"
                        for i, (_, rr) in enumerate(rep.iterrows(), start=1)
                        if normalize_media_url(rr.get("영수증사진", "")).startswith("http")
                    ]
                )
                h_r = (
                    "<html><head><meta charset='utf-8'><title>슈팅스타 유년부 비용집행내역</title><style>"
                    "@page{size:A4 portrait;margin:14mm 12mm;}"
                    "body{font-family:'Malgun Gothic','Apple SD Gothic Neo',sans-serif;max-width:210mm;margin:20px auto;padding:12px;color:#222;}"
                    "h1,h2{text-align:center;color:#0366d6;}"
                    ".summary{font-size:15px;font-weight:bold;text-align:right;margin-bottom:16px;border-bottom:2px solid #0366d6;padding-bottom:8px;}"
                    "table{width:100%;border-collapse:collapse;table-layout:fixed;margin-bottom:20px;}"
                    "th,td{border:1px solid #ddd;padding:6px;font-size:12px;word-break:break-word;} th{background:#f1f8ff;}"
                    ".c{text-align:center;} .r{text-align:right;white-space:nowrap;}"
                    ".rb{page-break-inside:avoid;border:1px solid #e2e8f0;padding:10px;margin:14px 0;border-radius:8px;text-align:center;}"
                    ".rb img{max-width:340px;max-height:420px;width:auto;height:auto;display:block;margin:8px auto;border:1px solid #ddd;}"
                    "@media print{body{margin:0;padding:0;max-width:none;}}"
                    "</style></head><body>"
                    f"<h1>{current_year}년 슈팅스타 유년부 비용집행내역</h1>"
                    f"<div class='summary'>조회 기간: {sd} ~ {ed} &nbsp;|&nbsp; 총합계: {int(rep['cn'].sum()):,}원</div>"
                    "<table><thead><tr><th style='width:7%;'>순번</th><th style='width:15%;'>날짜</th><th style='width:18%;'>구매처</th>"
                    "<th style='width:30%;'>내용</th><th style='width:14%;'>비용(원)</th><th style='width:16%;'>비고</th></tr></thead>"
                    f"<tbody>{rows_html}</tbody></table>"
                    f"<div style='page-break-before:always;'><h2>📸 지출 증빙 영수증 사본</h2>{imgs_html}</div></body></html>"
                )
                d1, d2 = st.columns(2, gap="small")
                d1.download_button(
                    "📥 엑셀(CSV) 다운로드",
                    data=disp.to_csv(index=False).encode("utf-8-sig"),
                    file_name=f"{current_year}_비용집행내역_{sd}_{ed}.csv",
                    mime="text/csv",
                    use_container_width=True,
                )
                d2.download_button(
                    "📄 인쇄/PDF 보고서 (HTML)",
                    data=h_r.encode("utf-8"),
                    file_name=f"{current_year}_비용집행보고서_{sd}_{ed}.html",
                    mime="text/html",
                    use_container_width=True,
                )
            else:
                st.warning("조건에 맞는 내역이 없습니다.")
        else:
            st.info("등록된 비용 집행 내역이 없습니다.")

    elif r_sub == "➕ 등록":
        if not rc.empty:
            with st.expander("📋 최근 비용집행 내역 보기 (날짜순 참고)", expanded=False):
                st.dataframe(rc[["날짜", "구매처", "내용", "비용", "비고"]].tail(5), use_container_width=True, hide_index=True)

        rk = f"nr_{current_year}"
        sp = photo_picker_stable("📎 영수증 사진 선택 (앨범/파일)", "영수증 촬영", rk)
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
                        with st.spinner("저장 및 날짜순 정렬 중..."):
                            pu = upload_staged_media(sp, f"영수증_{rv}") if sp else ""
                            gs_retry(
                                ws_r.append_row,
                                [len(df_r) + 1 if not df_r.empty else 1, rd, rv.strip(), rt.strip(), format_won(rco), rm.strip(), pu],
                            )
                            sync_sheet_sorted_by_date(ws_r, min_cols=7)
                        finish_and_return(f"✅ '{rv.strip()}' 영수증 등록 완료!", "rcpt_sub", "👀 조회", reset_media_keys=rk)
                    except Exception as err:
                        st.error(f"❌ 등록 실패: {format_api_error(err)}")

    elif r_sub == "📝 수정" and not rc.empty:
        opts = ["선택"] + rc.apply(
            lambda r: f"[{safe_str(r.get('날짜', ''))}] {safe_str(r.get('구매처', ''))} · {format_won(r['cn'])}",
            axis=1,
        ).tolist()
        si = st.selectbox("수정 대상 (날짜순)", range(len(opts)), format_func=lambda x: opts[x])
        if si > 0:
            t = rc.iloc[si - 1]
            ek = f"er_{t['sheet_row']}"
            sp = photo_picker_stable("📎 영수증 사진 변경 (앨범/파일)", "영수증 재촬영", ek)
            with st.form(f"erf_{t['sheet_row']}"):
                ed = st.date_input("날짜", parse_date_safe(t.get("날짜", ""))).strftime("%Y-%m-%d")
                ev = st.text_input("구매처", value=safe_str(t.get("구매처", "")))
                et = st.text_input("내용", value=safe_str(t.get("내용", "")))
                ec = st.number_input("비용", value=int(t["cn"]), step=1000)
                em = st.text_input("비고", value=safe_str(t.get("비고", "")))
                if st.form_submit_button("💾 수정 저장 (날짜순 자동정렬)", type="primary", use_container_width=True):
                    try:
                        with st.spinner("저장 및 정렬 중..."):
                            pu = (
                                (upload_staged_media(sp, f"영수증_{ev}") or safe_str(t.get("영수증사진", "")))
                                if sp
                                else safe_str(t.get("영수증사진", ""))
                            )
                            ri = int(t["sheet_row"])
                            chunked_update(
                                ws_r,
                                [
                                    gspread.Cell(ri, 2, ed),
                                    gspread.Cell(ri, 3, ev.strip()),
                                    gspread.Cell(ri, 4, et.strip()),
                                    gspread.Cell(ri, 5, format_won(ec)),
                                    gspread.Cell(ri, 6, em.strip()),
                                    gspread.Cell(ri, 7, pu),
                                ],
                            )
                            sync_sheet_sorted_by_date(ws_r, min_cols=7)
                        finish_and_return("✅ 영수증 수정 완료!", "rcpt_sub", "👀 조회", reset_media_keys=ek)
                    except Exception as err:
                        st.error(f"❌ 수정 실패: {format_api_error(err)}")

    elif r_sub == "🚨 삭제" and not rc.empty:
        opts = ["선택"] + rc.apply(
            lambda r: f"[{safe_str(r.get('날짜', ''))}] {safe_str(r.get('구매처', ''))} · {format_won(r['cn'])}",
            axis=1,
        ).tolist()
        si = st.selectbox("삭제 대상 (날짜순)", range(len(opts)), format_func=lambda x: opts[x], key="del_r")
        if st.button("🚨 삭제 실행", type="primary", use_container_width=True) and si > 0:
            try:
                with st.spinner("삭제 및 재정렬 중..."):
                    gs_retry(ws_r.delete_rows, int(rc.iloc[si - 1]["sheet_row"]))
                    sync_sheet_sorted_by_date(ws_r, min_cols=7)
                finish_and_return("✅ 영수증 삭제 완료!", "rcpt_sub", "👀 조회")
            except Exception as err:
                st.error(f"❌ 삭제 실패: {format_api_error(err)}")

elif st.session_state["current_menu"] == "💰 교사 회비 사용내역" and is_admin_user:
    st.markdown(f"#### 💰 {current_year}년 교사 회비 장부")
    t_in = df_in["입금액"].apply(parse_int_safe).sum() if not df_in.empty and "입금액" in df_in.columns else 0
    t_out = df_out["지출액"].apply(parse_int_safe).sum() if not df_out.empty and "지출액" in df_out.columns else 0
    balance = t_in - t_out

    st.markdown(
        f"<div class='summary-strip'>"
        f"<div class='summary-chip'>🟢 수입 <b>{format_won(t_in)}</b></div>"
        f"<div class='summary-chip'>🔴 지출 <b>{format_won(t_out)}</b></div>"
        f"<div class='summary-chip highlight'>💲 잔액 <b>{format_won(balance)}</b></div>"
        f"</div>",
        unsafe_allow_html=True,
    )

    din = (
        df_in.assign(ds=df_in["날짜"].apply(parse_date_for_sort)).sort_values(by=["ds", "sheet_row"]).reset_index(drop=True)
        if (not df_in.empty and "날짜" in df_in.columns)
        else pd.DataFrame()
    )
    dout = (
        df_out.assign(ds=df_out["날짜"].apply(parse_date_for_sort)).sort_values(by=["ds", "sheet_row"]).reset_index(drop=True)
        if (not df_out.empty and "날짜" in df_out.columns)
        else pd.DataFrame()
    )

    l_sub = render_sub_radio("dues_sub", ["👀 전체 조회", "➕ 등록", "📝 수정", "🚨 삭제"])

    if l_sub == "👀 전체 조회":
        cl1, cl2 = st.columns(2, gap="small")
        with cl1:
            st.markdown("##### 📥 수입 내역")
            if not din.empty:
                di = din[["날짜", "입금자명", "입금액", "비고"]].copy()
                di["입금액"] = di["입금액"].apply(format_won)
                st.dataframe(di, use_container_width=True, hide_index=True)
                st.download_button(
                    "📥 수입내역 CSV 다운로드",
                    data=di.to_csv(index=False).encode("utf-8-sig"),
                    file_name=f"{current_year}_회비_수입내역.csv",
                    mime="text/csv",
                    use_container_width=True,
                )
            else:
                st.info("수입 내역이 없습니다.")

        with cl2:
            st.markdown("##### 📤 지출 내역")
            if not dout.empty:
                do = dout[["날짜", "내용", "지출액", "비고"]].copy()
                do["지출액"] = do["지출액"].apply(format_won)
                st.dataframe(do, use_container_width=True, hide_index=True)
                st.download_button(
                    "📤 지출내역 CSV 다운로드",
                    data=do.to_csv(index=False).encode("utf-8-sig"),
                    file_name=f"{current_year}_회비_지출내역.csv",
                    mime="text/csv",
                    use_container_width=True,
                )
            else:
                st.info("지출 내역이 없습니다.")

        if not dout.empty and "영수증사진" in dout.columns:
            oimgs = dout[dout["영수증사진"].apply(lambda x: normalize_media_url(x).startswith("http"))]
            if not oimgs.empty:
                with st.expander(f"🖼️ 회비 지출 영수증 보기 ({len(oimgs)}장)", expanded=False):
                    for _, ro in oimgs.iterrows():
                        ou = normalize_media_url(ro.get("영수증사진", ""))
                        st.markdown(f"**{safe_str(ro.get('날짜', ''))} · {safe_str(ro.get('내용', ''))} ({format_won(ro.get('지출액', 0))})**")
                        st.markdown(
                            f"<a href='{ou}' target='_blank'><img src='{ou}' class='media-thumb' style='max-height:240px; margin-bottom:8px;'></a>",
                            unsafe_allow_html=True,
                        )

        in_rows_html = (
            "".join(
                [
                    f"<tr><td class='c'>{i}</td><td class='c'>{esc(r.get('날짜', ''))}</td>"
                    f"<td class='c'>{esc(r.get('입금자명', ''))}</td><td class='r'>{parse_int_safe(r.get('입금액', 0)):,}</td>"
                    f"<td>{esc(r.get('비고', ''))}</td></tr>"
                    for i, (_, r) in enumerate(din.iterrows(), start=1)
                ]
            )
            if not din.empty
            else "<tr><td colspan='5' class='c'>입금 내역이 없습니다.</td></tr>"
        )
        out_rows_html = (
            "".join(
                [
                    f"<tr><td class='c'>{i}</td><td class='c'>{esc(r.get('날짜', ''))}</td>"
                    f"<td>{esc(r.get('내용', ''))}</td><td class='r'>{parse_int_safe(r.get('지출액', 0)):,}</td>"
                    f"<td>{esc(r.get('비고', ''))}</td></tr>"
                    for i, (_, r) in enumerate(dout.iterrows(), start=1)
                ]
            )
            if not dout.empty
            else "<tr><td colspan='5' class='c'>지출 내역이 없습니다.</td></tr>"
        )
        out_imgs_html = (
            "".join(
                [
                    f"<div class='rb'><strong>[지출 No.{i}] {esc(r.get('날짜', ''))} - {esc(r.get('내용', ''))} ({format_won(r.get('지출액', 0))})</strong><br>"
                    f"<small>{esc(r.get('비고', ''))}</small><img src='{normalize_media_url(r.get('영수증사진', ''))}' alt='영수증'></div>"
                    for i, (_, r) in enumerate(dout.iterrows(), start=1)
                    if normalize_media_url(r.get("영수증사진", "")).startswith("http")
                ]
            )
            if not dout.empty
            else ""
        )

        hl = (
            "<html><head><meta charset='utf-8'><title>교사 회비 사용내역 보고서</title><style>"
            "@page{size:A4 portrait;margin:14mm 12mm;}"
            "body{font-family:'Malgun Gothic','Apple SD Gothic Neo',sans-serif;max-width:210mm;margin:20px auto;padding:12px;color:#222;}"
            "h1,h2{text-align:center;color:#0366d6;}"
            ".summary-box{padding:10px;background:#f1f8ff;border:1px solid #cce5ff;border-radius:8px;margin-bottom:18px;font-weight:bold;text-align:center;}"
            "table{width:100%;border-collapse:collapse;table-layout:fixed;margin-bottom:20px;}"
            "th,td{border:1px solid #ddd;padding:6px;font-size:12px;word-break:break-word;} th{background:#f1f8ff;}"
            ".c{text-align:center;} .r{text-align:right;white-space:nowrap;}"
            ".rb{page-break-inside:avoid;border:1px solid #e2e8f0;padding:10px;margin:12px 0;border-radius:8px;text-align:center;}"
            ".rb img{max-width:340px;max-height:420px;width:auto;height:auto;display:block;margin:8px auto;border:1px solid #ddd;}"
            "@media print{body{margin:0;padding:0;max-width:none;}}"
            "</style></head><body>"
            f"<h1>{current_year}년 교사 회비 사용내역 보고서</h1>"
            f"<div class='summary-box'>출력일: {datetime.date.today()} &nbsp;|&nbsp; 누적 수입: {format_won(t_in)} &nbsp;|&nbsp; 누적 지출: {format_won(t_out)} &nbsp;|&nbsp; 현재 잔액: {format_won(balance)}</div>"
            "<h2>📥 1. 회비 입금 내역</h2><table><thead><tr><th style='width:8%;'>순번</th><th style='width:16%;'>날짜</th><th style='width:22%;'>입금자명</th><th style='width:18%;'>입금액(원)</th><th style='width:36%;'>비고</th></tr></thead>"
            f"<tbody>{in_rows_html}</tbody></table>"
            "<h2>📤 2. 회비 지출 내역</h2><table><thead><tr><th style='width:8%;'>순번</th><th style='width:16%;'>날짜</th><th style='width:34%;'>내용</th><th style='width:18%;'>지출액(원)</th><th style='width:24%;'>비고</th></tr></thead>"
            f"<tbody>{out_rows_html}</tbody></table>"
            f"<div style='page-break-before:always;'><h2>📸 3. 회비 지출 영수증 사본</h2>{out_imgs_html}</div></body></html>"
        )

        b1, b2 = st.columns(2, gap="small")
        b1.download_button(
            "📄 회비장부 인쇄/PDF 보고서 (HTML)",
            data=hl.encode("utf-8"),
            file_name=f"{current_year}_교사회비사용내역_{datetime.date.today()}.html",
            mime="text/html",
            use_container_width=True,
        )
        if b2.button("🔄 회비 시트 날짜순 정리", use_container_width=True):
            try:
                with st.spinner("회비 시트를 날짜순으로 정렬 중..."):
                    sync_sheet_sorted_by_date(ws_in, min_cols=5)
                    sync_sheet_sorted_by_date(ws_out, min_cols=6)
                finish_and_return("✅ 회비 시트를 날짜순으로 정렬했습니다!", "dues_sub", "👀 전체 조회")
            except Exception as err:
                st.error(f"❌ 정렬 실패: {format_api_error(err)}")

    elif l_sub == "➕ 등록":
        rsub = render_sub_radio("dues_reg_sub", ["📥 입금 등록", "📤 지출 등록"])
        if rsub == "📥 입금 등록":
            if not din.empty:
                with st.expander("📋 기존 입금 내역 보기 (날짜순 참고)", expanded=False):
                    st.dataframe(din[["날짜", "입금자명", "입금액", "비고"]].tail(5), use_container_width=True, hide_index=True)
            with st.form(f"nin_{current_year}"):
                d = st.date_input("입금 일자", datetime.date.today()).strftime("%Y-%m-%d")
                nm = st.text_input("입금자명")
                am = st.number_input("입금액 (원)", min_value=0, step=1000)
                mm = st.text_input("비고")
                if st.form_submit_button("💾 입금 등록 (날짜순 자동정렬)", type="primary", use_container_width=True):
                    if nm.strip() and am > 0:
                        try:
                            with st.spinner("저장 중..."):
                                gs_retry(ws_in.append_row, [len(df_in) + 1 if not df_in.empty else 1, d, nm.strip(), format_won(am), mm.strip()])
                                sync_sheet_sorted_by_date(ws_in, min_cols=5)
                            finish_and_return("✅ 입금 내역 등록 완료!", "dues_sub", "👀 전체 조회")
                        except Exception as err:
                            st.error(f"❌ 등록 실패: {format_api_error(err)}")
                    else:
                        st.error("입금자명과 입금액을 입력해주세요.")
        else:
            if not dout.empty:
                with st.expander("📋 기존 지출 내역 보기 (날짜순 참고)", expanded=False):
                    st.dataframe(dout[["날짜", "내용", "지출액", "비고"]].tail(5), use_container_width=True, hide_index=True)
            ok = f"nout_{current_year}"
            sp = photo_picker_stable("📎 영수증 사진 선택 (앨범/파일)", "회비 영수증 촬영", ok)
            with st.form(f"noutf_{current_year}"):
                d = st.date_input("지출 일자", datetime.date.today()).strftime("%Y-%m-%d")
                ct = st.text_input("내용")
                am = st.number_input("지출액 (원)", min_value=0, step=1000)
                mm = st.text_input("비고")
                if st.form_submit_button("💾 지출 등록 (날짜순 자동정렬)", type="primary", use_container_width=True):
                    if ct.strip() and am > 0:
                        try:
                            with st.spinner("저장 중..."):
                                pu = upload_staged_media(sp, f"회비지출_{ct}") if sp else ""
                                gs_retry(ws_out.append_row, [len(df_out) + 1 if not df_out.empty else 1, d, ct.strip(), format_won(am), mm.strip(), pu])
                                sync_sheet_sorted_by_date(ws_out, min_cols=6)
                            finish_and_return("✅ 지출 내역 등록 완료!", "dues_sub", "👀 전체 조회", reset_media_keys=ok)
                        except Exception as err:
                            st.error(f"❌ 등록 실패: {format_api_error(err)}")
                    else:
                        st.error("내용과 금액을 입력해주세요.")

    elif l_sub == "📝 수정":
        et = st.radio("수정할 장부", ["입금 장부", "지출 장부"], horizontal=True)
        if et == "입금 장부" and not din.empty:
            opts = ["선택"] + din.apply(
                lambda r: f"[{r.get('날짜', '')}] {r.get('입금자명', '')} · {format_won(r.get('입금액', 0))}",
                axis=1,
            ).tolist()
            si = st.selectbox("수정 내역 (날짜순)", range(len(opts)), format_func=lambda x: opts[x])
            if si > 0:
                t = din.iloc[si - 1]
                with st.form(f"ein_{t['sheet_row']}"):
                    ed = st.date_input("날짜", parse_date_safe(t.get("날짜", ""))).strftime("%Y-%m-%d")
                    en = st.text_input("입금자명", value=safe_str(t.get("입금자명", "")))
                    ea = st.number_input("입금액", value=parse_int_safe(t.get("입금액", 0)), step=1000)
                    em = st.text_input("비고", value=safe_str(t.get("비고", "")))
                    if st.form_submit_button("💾 저장 (날짜순 자동정렬)", type="primary", use_container_width=True):
                        try:
                            with st.spinner("수정 중..."):
                                ri = int(t["sheet_row"])
                                chunked_update(
                                    ws_in,
                                    [
                                        gspread.Cell(ri, 2, ed),
                                        gspread.Cell(ri, 3, en.strip()),
                                        gspread.Cell(ri, 4, format_won(ea)),
                                        gspread.Cell(ri, 5, em.strip()),
                                    ],
                                )
                                sync_sheet_sorted_by_date(ws_in, min_cols=5)
                            finish_and_return("✅ 입금 내역 수정 완료!", "dues_sub", "👀 전체 조회")
                        except Exception as err:
                            st.error(f"❌ 수정 실패: {format_api_error(err)}")

        elif et == "지출 장부" and not dout.empty:
            opts = ["선택"] + dout.apply(
                lambda r: f"[{r.get('날짜', '')}] {r.get('내용', '')} · {format_won(r.get('지출액', 0))}",
                axis=1,
            ).tolist()
            si = st.selectbox("수정 내역 (날짜순)", range(len(opts)), format_func=lambda x: opts[x])
            if si > 0:
                t = dout.iloc[si - 1]
                ek = f"eout_{t['sheet_row']}"
                sp = photo_picker_stable("📎 영수증 사진 변경 (앨범/파일)", "회비 영수증 재촬영", ek)
                with st.form(f"eoutf_{t['sheet_row']}"):
                    ed = st.date_input("날짜", parse_date_safe(t.get("날짜", ""))).strftime("%Y-%m-%d")
                    ec = st.text_input("내용", value=safe_str(t.get("내용", "")))
                    ea = st.number_input("지출액", value=parse_int_safe(t.get("지출액", 0)), step=1000)
                    em = st.text_input("비고", value=safe_str(t.get("비고", "")))
                    if st.form_submit_button("💾 저장 (날짜순 자동정렬)", type="primary", use_container_width=True):
                        try:
                            with st.spinner("수정 중..."):
                                pu = (
                                    (upload_staged_media(sp, f"회비지출_{ec}") or safe_str(t.get("영수증사진", "")))
                                    if sp
                                    else safe_str(t.get("영수증사진", ""))
                                )
                                ri = int(t["sheet_row"])
                                chunked_update(
                                    ws_out,
                                    [
                                        gspread.Cell(ri, 2, ed),
                                        gspread.Cell(ri, 3, ec.strip()),
                                        gspread.Cell(ri, 4, format_won(ea)),
                                        gspread.Cell(ri, 5, em.strip()),
                                        gspread.Cell(ri, 6, pu),
                                    ],
                                )
                                sync_sheet_sorted_by_date(ws_out, min_cols=6)
                            finish_and_return("✅ 지출 내역 수정 완료!", "dues_sub", "👀 전체 조회", reset_media_keys=ek)
                        except Exception as err:
                            st.error(f"❌ 수정 실패: {format_api_error(err)}")

    elif l_sub == "🚨 삭제":
        dt = st.radio("삭제 장부", ["입금 장부", "지출 장부"], horizontal=True)
        if dt == "입금 장부" and not din.empty:
            opts = ["선택"] + din.apply(
                lambda r: f"[{r.get('날짜', '')}] {r.get('입금자명', '')} · {format_won(r.get('입금액', 0))}",
                axis=1,
            ).tolist()
            si = st.selectbox("삭제 내역 (날짜순)", range(len(opts)), format_func=lambda x: opts[x])
            if st.button("🚨 삭제 실행", type="primary", use_container_width=True) and si > 0:
                try:
                    with st.spinner("삭제 및 재정렬 중..."):
                        gs_retry(ws_in.delete_rows, int(din.iloc[si - 1]["sheet_row"]))
                        sync_sheet_sorted_by_date(ws_in, min_cols=5)
                    finish_and_return("✅ 입금 내역 삭제 완료!", "dues_sub", "👀 전체 조회")
                except Exception as err:
                    st.error(f"❌ 삭제 실패: {format_api_error(err)}")
        elif dt == "지출 장부" and not dout.empty:
            opts = ["선택"] + dout.apply(
                lambda r: f"[{r.get('날짜', '')}] {r.get('내용', '')} · {format_won(r.get('지출액', 0))}",
                axis=1,
            ).tolist()
            si = st.selectbox("삭제 내역 (날짜순)", range(len(opts)), format_func=lambda x: opts[x])
            if st.button("🚨 삭제 실행", type="primary", use_container_width=True) and si > 0:
                try:
                    with st.spinner("삭제 및 재정렬 중..."):
                        gs_retry(ws_out.delete_rows, int(dout.iloc[si - 1]["sheet_row"]))
                        sync_sheet_sorted_by_date(ws_out, min_cols=6)
                    finish_and_return("✅ 지출 내역 삭제 완료!", "dues_sub", "👀 전체 조회")
                except Exception as err:
                    st.error(f"❌ 삭제 실패: {format_api_error(err)}")
