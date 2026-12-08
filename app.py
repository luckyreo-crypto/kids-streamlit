import streamlit as st
import gspread
from gspread.utils import rowcol_to_a1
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

# ==========================================
# 1. 전역 설정 및 연도 접속 매핑
# ==========================================
st.set_page_config(page_title="슈팅스타 통합관리", page_icon="🌱", layout="wide")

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

ROLE_OPTIONS = ["학생", "선생님", "목사님", "전도사님"]
INACTIVE_REASONS = ["이사", "졸업", "안나옴", "기타"]
INACTIVE_STATUS_ALL = set(INACTIVE_REASONS + ["비활성", "타교회"])
GUBUN_OPTIONS = ["학생", "새친구", "선생님", "목사님", "전도사님", "이사", "졸업", "안나옴", "기타"]

DEFAULT_CLASS_TEMPLATES = [
    "1학년", "2학년", "3학년",
    "1-1", "1-2", "1-3", "1-4",
    "2-1", "2-2", "2-3", "2-4",
    "3-1", "3-2", "3-3", "3-4",
]

ROSTER_2027_HEADERS = [
    "학생ID", "학년(담임)", "이름", "사진", "생년월일", "구분",
    "등록일", "변동일", "학교", "부모(아빠/엄마)", "연락처", "주소",
    "비고1", "비고2"
]

FINANCE_MENUS = {"🧾 비용집행관리", "💰 교사 회비 사용내역"}
DEFAULT_FONT_PX = 20.8

if "selected_year" not in st.session_state:
    st.session_state["selected_year"] = "2027"
if "base_font_size" not in st.session_state:
    st.session_state["base_font_size"] = DEFAULT_FONT_PX
if "authenticated" not in st.session_state:
    st.session_state["authenticated"] = False
if "user_role_level" not in st.session_state:
    st.session_state["user_role_level"] = "guest"
if "current_menu" not in st.session_state:
    st.session_state["current_menu"] = "🏫 반"
if "last_sync_time" not in st.session_state:
    st.session_state["last_sync_time"] = datetime.datetime.now().strftime("%H:%M:%S")
if "att_focus_class" not in st.session_state:
    st.session_state["att_focus_class"] = "전체보기"
if "camera_facing" not in st.session_state:
    st.session_state["camera_facing"] = "environment"  # "environment"(후면) | "user"(전면)

for k, default_v in [
    ("m_sub", "👀 전체보기"),
    ("p_sub", "👀 보기"),
    ("b_sub", "👀 보기"),
    ("e_sub", "📂 보기 및 PDF"),
    ("rcpt_sub", "👀 조회"),
    ("dues_sub", "👀 전체 조회"),
    ("dues_reg_sub", "📥 입금 등록"),
]:
    if k not in st.session_state:
        st.session_state[k] = default_v

def select_year_callback(year_str: str):
    if st.session_state.get("selected_year") != year_str:
        st.session_state["selected_year"] = year_str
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

current_year = st.session_state["selected_year"]
ACTIVE_SHEET_ID = YEAR_CONFIG[current_year]["sheet_id"]
start_date = YEAR_CONFIG[current_year]["start_date"]
font_px = float(st.session_state["base_font_size"])

st.markdown('<div id="top-anchor"></div><a href="#top-anchor" class="fab-button">⬆ 맨 위로</a>', unsafe_allow_html=True)

st.html(
    """
    <script>
    const parentDoc = window.parent.document;
    let metaViewport = parentDoc.querySelector('meta[name="viewport"]');
    if (!metaViewport) {
        metaViewport = parentDoc.createElement('meta');
        metaViewport.name = 'viewport';
        parentDoc.head.appendChild(metaViewport);
    }
    metaViewport.content = 'width=device-width, initial-scale=1.0, maximum-scale=5.0, user-scalable=yes';
    </script>
    """
)

st.markdown(f"""
    <style>
    html {{ font-size: {font_px:.1f}px !important; scroll-behavior: smooth; }}
    body, p, div, span, label, li {{ font-size: 1rem; }}
    button, input, select, textarea, div[data-testid="stToggle"] {{
        touch-action: manipulation !important;
        font-size: 1rem !important;
    }}
    input[type="text"], input[type="password"], input[type="number"], textarea, div[data-baseweb="select"] {{
        min-height: 50px !important;
        border-radius: 10px !important;
        font-size: 1rem !important;
    }}
    button {{
        min-height: 44px !important;
        border-radius: 10px !important;
        font-weight: 700 !important;
    }}

    .year-banner {{
        background-color: #f4f8ff;
        border: 1px solid #cfe2ff;
        border-left: 6px solid #0366d6;
        border-radius: 10px;
        padding: 10px 14px;
        margin-bottom: 12px;
        display: flex;
        align-items: center;
        justify-content: space-between;
        flex-wrap: wrap;
        gap: 8px;
    }}
    .class-header {{
        background-color: #f1f8ff;
        padding: 10px 14px;
        border-radius: 8px;
        color: #0366d6;
        font-weight: 800;
        font-size: 1.15rem;
        margin-top: 12px;
        margin-bottom: 8px;
        border-left: 5px solid #0366d6;
    }}
    .fab-button {{
        position: fixed;
        bottom: 20px;
        right: 20px;
        background-color: rgba(3, 102, 214, 0.94);
        color: white !important;
        padding: 12px 18px;
        border-radius: 26px;
        text-decoration: none;
        font-weight: 800;
        font-size: 0.95rem;
        box-shadow: 0 4px 12px rgba(0,0,0,0.22);
        z-index: 999999;
    }}

    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card) {{
        padding: 8px 10px !important;
        border-radius: 12px !important;
        margin-bottom: 6px !important;
        border: 1px solid #dce4ec !important;
        background-color: #ffffff !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card):hover {{
        background-color: #f8fbff !important;
        border-color: #0366d6 !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.compact-member-card) button {{
        min-height: 38px !important;
        padding: 2px 8px !important;
        font-size: 1.05rem !important;
    }}

    .member-photo-col {{
        display: flex;
        flex-direction: column;
        align-items: center;
        justify-content: center;
        gap: 4px;
    }}
    .simple-avatar {{
        width: 58px;
        height: 58px;
        border-radius: 50%;
        object-fit: cover;
        display: block;
    }}
    .simple-avatar-icon {{
        width: 58px;
        height: 58px;
        border-radius: 50%;
        background-color: #eef6ff;
        display: flex;
        align-items: center;
        justify-content: center;
        font-size: 26px;
    }}
    .photo-under-badge {{
        font-size: 0.78rem;
        font-weight: 800;
        color: #b91c1c;
        background-color: #fee2e2;
        border: 1px solid #fca5a5;
        border-radius: 6px;
        padding: 1px 6px;
        text-align: center;
        line-height: 1.2;
        max-width: 100%;
        word-break: keep-all;
    }}
    .member-name-wrap {{
        font-size: 1.15rem;
        line-height: 1.25;
        display: flex;
        align-items: center;
        gap: 6px;
        flex-wrap: wrap;
        min-height: 58px;
    }}

    div[data-testid="stVerticalBlockBorderWrapper"]:has(.attendance-card) div[data-testid="stToggle"] {{
        padding: 0 !important;
        margin: 0 !important;
        min-height: 58px !important;
        display: flex;
        align-items: center;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.attendance-card) div[data-testid="stToggle"] label p {{
        font-size: 1.12rem !important;
        font-weight: 800 !important;
        color: #111 !important;
    }}

    .media-grid {{
        display: grid;
        grid-template-columns: repeat(auto-fill, minmax(170px, 1fr));
        gap: 10px;
        width: 100%;
    }}
    .media-thumb {{
        width: 100%;
        max-height: 240px;
        object-fit: contain;
        border-radius: 8px;
        background: #f8fafc;
        border: 1px solid #e2e8f0;
    }}
    .video-box {{
        grid-column: 1 / -1;
        width: 100%;
        background: #000000;
        border-radius: 10px;
        overflow: hidden;
        margin: 6px 0;
    }}
    .video-box iframe, .video-box video {{
        width: 100%;
        height: 200px;
        max-height: 55vh;
        object-fit: contain;
        border: none;
        display: block;
    }}

    .compact-member-card, .attendance-card {{ display: none; }}
    </style>
""", unsafe_allow_html=True)

# ==========================================
# 2. 로그인 제어 (관리자 / 일반사용자 분리)
# ==========================================
admin_pwd = get_secret_safe("admin_password", "")
user_pwd = get_secret_safe("user_password", "")

if not st.session_state["authenticated"]:
    col1, col2, col3 = st.columns([1, 2, 1], gap="small")
    with col2:
        with st.container(border=True):
            st.markdown(f"<h2 style='text-align: center; color: #0366d6;'>🌱 {current_year} 슈팅스타 통합관리</h2>", unsafe_allow_html=True)
            st.markdown("<p style='text-align: center; color: #555; margin-bottom: 6px;'>접속할 연도를 선택하세요</p>", unsafe_allow_html=True)
            render_year_switcher("login")
            st.markdown("<p style='text-align: center; color: gray; margin-top: 12px;'>관리자 또는 일반사용자 비밀번호를 입력해주세요.</p>", unsafe_allow_html=True)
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
# 3. 공통 유틸리티 및 통합 등록/카메라 함수
# ==========================================
def switch_menu_callback(menu_name, class_filter=None):
    if menu_name in FINANCE_MENUS and not is_admin_user:
        menu_name = "🏫 반"
    st.session_state["current_menu"] = menu_name
    st.session_state["menu_radio"] = menu_name
    if class_filter is not None:
        st.session_state["att_focus_class"] = class_filter

def safe_str(val):
    if pd.isna(val) or str(val).strip() in ["None", "nan", "NaT", ""]:
        return ""
    return str(val).strip()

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
        return f"{m1} / [특이사항] {m2}"
    if m2:
        return f"[특이사항] {m2}"
    return m1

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

def is_inactive_row(row) -> bool:
    g = get_gubun_value(row)
    if g in INACTIVE_STATUS_ALL:
        return True
    if g.startswith("비활성"):
        return True
    return False

def get_inactive_display_text(row) -> str:
    g = get_gubun_value(row)
    if not is_inactive_row(row):
        return ""
    if g.startswith("비활성"):
        extra = re.sub(r"^비활성\s*[:\-/]?\s*", "", g).strip()
        if extra:
            return extra
    if g in ["비활성", "타교회"]:
        m2 = get_memo2(row)
        m1 = get_memo1(row)
        return m2 or m1 or g
    return g

def is_new_friend_row(row) -> bool:
    g = get_gubun_value(row)
    m = get_combined_memo(row)
    return (g == "새친구") or ("새친구" in m)

def get_role(row) -> str:
    role_lbl = normalize_role_label(row)
    if role_lbl in ["목사님", "교역자"]:
        return "pastor"
    if role_lbl in ["전도사님", "선생님", "교사"]:
        return "teacher"
    return "student"

def natural_sort_key(s):
    return [int(t) if t.isdigit() else t.lower() for t in re.split("([0-9]+)", str(s).replace(" ", ""))]

def class_sort_key(c):
    c_str = str(c).replace(" ", "")
    priority = 1
    if any(k in c_str for k in ["교역자", "전도사", "목사"]):
        priority = 3
    elif any(k in c_str for k in ["선생님", "교사"]):
        priority = 2
    return (priority, natural_sort_key(c_str))

def get_teacher_rank(name, memo):
    text = f"{name} {memo}"
    match = re.search(r"\[(\d+)\]", text)
    if match:
        return int(match.group(1))
    if "목사" in text:
        return 5
    if "전도사" in text:
        return 10
    if "부장" in text:
        return 20
    if "부감" in text:
        return 30
    if "총무" in text:
        return 40
    if "회계" in text:
        return 50
    return 60

def is_enrolled_at_date(row, target_date):
    reg_str = safe_str(row.get("등록일", ""))
    if reg_str and parse_date_safe(reg_str) > target_date:
        return False
    if is_inactive_row(row):
        change_str = safe_str(row.get("변동일", ""))
        if change_str:
            return parse_date_safe(change_str) > target_date
        return False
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
    if w_str.endswith("주"):
        return f"{w_str} ({get_date_from_week_str(w_str).strftime('%m/%d')})"
    return w_str

def is_video_url(url: str) -> bool:
    u = safe_str(url).lower()
    if not u:
        return False
    return ("vid=1" in u) or any(ext in u for ext in [".mp4", ".mov", ".m4v", ".webm"])

def normalize_media_url(url: str) -> str:
    return safe_str(url).replace("&vid=1", "").replace("?vid=1", "")

def clean_person_name_for_match(name: str) -> str:
    n = re.sub(r"\([^)]*\)", "", safe_str(name))
    return re.sub(r"\s+", "", n)

def resolve_media_source(uploaded_file, camera_file):
    if camera_file is not None:
        return camera_file
    return uploaded_file

def camera_direction_controls(key_prefix: str):
    """모바일 앞면/뒷면 카메라 방향 선택 상태 및 안내 표시"""
    facing_options = {"environment": "📷 후면 카메라 (바깥쪽)", "user": "🤳 전면 카메라 (셀카/앞면)"}
    cur_f = st.session_state.get("camera_facing", "environment")
    sel_f = st.radio(
        "카메라 방향",
        list(facing_options.keys()),
        index=0 if cur_f == "environment" else 1,
        format_func=lambda k: facing_options[k],
        horizontal=True,
        key=f"{key_prefix}_facing_radio",
    )
    st.session_state["camera_facing"] = sel_f
    st.caption(
        "💡 기기/브라우저 카메라 화면에 전환 버튼이 없는 경우, 모바일 기본 카메라 앱으로 앞/뒤 전환해 촬영한 뒤 [파일/앨범]에서 고르면 바로 반영됩니다."
    )
    return sel_f

def upload_photo(file, name):
    if file is None:
        return ""
    img = None
    buf = None
    file_data = None
    b64 = None
    payload = None
    try:
        orig_name = safe_str(getattr(file, "name", "")) or "photo.jpg"
        raw_bytes = file.getvalue()
        if not raw_bytes or len(raw_bytes) < 16:
            st.error(f"❌ '{orig_name}' 이미지 데이터를 읽지 못했습니다. 다시 촬영하거나 선택해주세요.")
            return ""

        orig_ext = "." + orig_name.split(".")[-1].strip().lower() if "." in orig_name else ".jpg"
        clean_name = re.sub(r"[^a-zA-Z0-9ㄱ-ㅣ가-힣_-]", "", str(name).strip()) or "첨부파일"
        unique_id = str(uuid.uuid4())[:5]
        final_filename = f"{clean_name}_{int(time.time())}_{unique_id}{orig_ext}"
        safe_mime_type = safe_str(getattr(file, "type", "")) or "image/jpeg"
        file_data = raw_bytes
        del raw_bytes

        is_vid = safe_mime_type.startswith("video/") or any(ext in orig_ext for ext in [".mp4", ".mov", ".m4v", ".webm"])

        if not is_vid:
            try:
                from PIL import Image, ImageOps
                img = Image.open(io.BytesIO(file_data))
                try:
                    img = ImageOps.exif_transpose(img)
                except Exception:
                    pass
                if img.mode != "RGB":
                    img = img.convert("RGB")
                img.thumbnail((800, 800))
                buf = io.BytesIO()
                img.save(buf, format="JPEG", quality=78, optimize=True)
                file_data = buf.getvalue()
                safe_mime_type = "image/jpeg"
                final_filename = final_filename.rsplit(".", 1)[0] + ".jpg"
            except Exception:
                if not safe_mime_type.startswith("image/"):
                    safe_mime_type = "image/jpeg"
            finally:
                if img is not None:
                    try:
                        img.close()
                    except Exception:
                        pass
                if buf is not None:
                    try:
                        buf.close()
                    except Exception:
                        pass
                img = None
                buf = None

        b64 = base64.b64encode(file_data).decode("utf-8")
        del file_data
        file_data = None

        payload = {
            "fileName": final_filename,
            "mimeType": safe_mime_type,
            "base64Data": b64,
        }
        del b64
        b64 = None

        proxy_key = get_secret_safe("PROXY_AUTH_KEY", "")
        auth_header = {"Authorization": f"Bearer {proxy_key}"} if proxy_key else {}
        res_url = ""
        last_err = ""

        for attempt in range(3):
            try:
                headers_req = auth_header if (attempt == 0 and auth_header) else {}
                res = requests.post(GOOGLE_PROXY_URL, json=payload, headers=headers_req, timeout=120)
                if res.status_code == 200:
                    try:
                        res_json = res.json()
                        url = safe_str(res_json.get("fileUrl", ""))
                        if url:
                            if is_vid and "vid=1" not in url:
                                url += "&vid=1" if "?" in url else "?vid=1"
                            st.toast(f"✅ '{orig_name}' 첨부 완료!", icon="🎉")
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
        for obj in [img, buf, file_data, b64, payload]:
            if obj is not None:
                try:
                    del obj
                except Exception:
                    pass
        gc.collect()

def chunked_update(worksheet, cells, chunk_size=200):
    if not cells:
        return
    for i in range(0, len(cells), chunk_size):
        worksheet.update_cells(cells[i:i + chunk_size])
        time.sleep(0.4)

def finish_and_return(msg: str, next_sub_key: str = None, next_sub_val: str = None):
    """저장/등록 완료 안내 후 팝업을 닫고 전 화면으로 즉시 복귀"""
    if next_sub_key and next_sub_val is not None:
        st.session_state[next_sub_key] = next_sub_val
    st.session_state["last_sync_time"] = datetime.datetime.now().strftime("%H:%M:%S")
    st.toast(msg, icon="✅")
    st.success(msg)
    st.cache_data.clear()
    time.sleep(0.6)
    st.rerun()

# ==========================================
# 4. 구글 시트 연동 및 기존 사진 자동 매칭
# ==========================================
@st.cache_resource
def init_connection():
    scopes = ["https://www.googleapis.com/auth/spreadsheets", "https://www.googleapis.com/auth/drive"]
    creds = Credentials.from_service_account_info(st.secrets["gcp_service_account"], scopes=scopes)
    return gspread.authorize(creds)

@st.cache_resource
def get_worksheets_for_sheet(sheet_id: str):
    client = init_connection()
    sh = client.open_by_key(sheet_id)

    def safe_get_or_create(title, rows, cols, headers=None):
        try:
            return sh.worksheet(title)
        except Exception:
            ws_new = sh.add_worksheet(title, rows, cols)
            if headers:
                ws_new.append_row(headers)
            return ws_new

    ws_m = safe_get_or_create("교적부", 300, 70, ROSTER_2027_HEADERS)
    ws_a = safe_get_or_create("활동간식", 500, 20, ["날짜", "활동명", "세부내용", "공지사항"] + [f"사진{i}" for i in range(1, 16)] + ["등록일"])
    ws_s = safe_get_or_create("주차별통계", 200, 15, ["주차", "행사명", "유년부 재적", "유년부 출석", "추가", "유년부 합계", "교사재적", "교사출석", "총합", "비고", "업데이트일시"])
    ws_r = safe_get_or_create("영수증", 500, 10, ["번호", "날짜", "구매처", "내용", "비용", "비고", "영수증사진"])
    ws_in = safe_get_or_create("회비입금", 500, 10, ["번호", "날짜", "입금자명", "입금액", "비고"])
    ws_out = safe_get_or_create("회비지출", 500, 10, ["번호", "날짜", "내용", "지출액", "비고", "영수증사진"])
    ws_p = safe_get_or_create("기도순서", 500, 5, ["번호", "날짜", "이름", "비고"])
    ws_b = safe_get_or_create("주보관리", 60, 10, ["주차", "날짜", "주보이미지1", "주보이미지2", "비고", "업데이트일시"])
    return ws_m, ws_a, ws_s, ws_r, ws_in, ws_out, ws_p, ws_b

@st.cache_data(ttl=20, max_entries=6)
def fetch_sheet_values_by_id(sheet_id: str):
    return [ws_item.get_all_values() for ws_item in get_worksheets_for_sheet(sheet_id)]

@st.cache_data(ttl=120, max_entries=2)
def build_legacy_photo_lookup(current_sheet_id: str) -> dict:
    photo_map = {}
    candidate_ids = [YEAR_CONFIG["2026"]["sheet_id"], current_sheet_id]
    seen_ids = set()
    for sid in candidate_ids:
        if not sid or sid in seen_ids:
            continue
        seen_ids.add(sid)
        try:
            vals_all = fetch_sheet_values_by_id(sid)
            if not vals_all or len(vals_all[0]) < 2:
                continue
            m_vals = vals_all[0]
            h_row = [str(c).strip() for c in m_vals[0]]
            if "사진" not in h_row or "이름" not in h_row:
                continue
            p_idx = h_row.index("사진")
            n_idx = h_row.index("이름")
            id_idx = h_row.index("학생ID") if "학생ID" in h_row else -1
            for r_vals in m_vals[1:]:
                if len(r_vals) <= max(p_idx, n_idx):
                    continue
                p_url = safe_str(r_vals[p_idx])
                nm_raw = safe_str(r_vals[n_idx])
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
    sid = safe_str(row.get("학생ID", ""))
    nm = safe_str(row.get("이름", ""))
    cnm = clean_person_name_for_match(nm)
    for key in [f"id:{sid}", f"name:{cnm}", f"raw_name:{nm}"]:
        if key and photo_lookup.get(key, "").startswith("http"):
            return photo_lookup[key]
    return ""

def force_refresh_data():
    st.cache_data.clear()
    st.session_state["last_sync_time"] = datetime.datetime.now().strftime("%H:%M:%S")
    st.rerun()

def append_member_record(
    ws_target,
    sheet_headers,
    name: str,
    class_name: str,
    gubun: str,
    birth_str: str = "",
    reg_date_str: str = "",
    school: str = "",
    memo1: str = "",
    memo2: str = "",
    photo_file=None,
    is_inactive_flag: bool = False,
):
    """모든 등록 경로(교적부 인원추가, 반별 새친구 추가 등)에서 일관된 방식으로 교적부 행 추가"""
    clean_nm = safe_str(name)
    clean_cls = safe_str(class_name)
    p_url = upload_photo(photo_file, clean_nm) if photo_file is not None else ""
    if not p_url:
        p_url = match_existing_photo({"이름": clean_nm}, build_legacy_photo_lookup(ACTIVE_SHEET_ID))

    actual_h = [str(h).strip() for h in ws_target.row_values(1)] if ws_target is not None else list(sheet_headers)
    if not actual_h:
        actual_h = list(ROSTER_2027_HEADERS)

    needed = ["구분", "비고1", "비고2", "사진", "생년월일", "등록일", "변동일"]
    missing = [col for col in needed if col not in actual_h]
    if missing and ws_target is not None:
        start_c = len(actual_h) + 1
        h_cells = []
        for idx_m, mc in enumerate(missing):
            actual_h.append(mc)
            h_cells.append(gspread.Cell(1, start_c + idx_m, mc))
        try:
            chunked_update(ws_target, h_cells)
        except Exception:
            ws_target.add_cols(5)
            chunked_update(ws_target, h_cells)

    h_map = {str(h).strip(): idx for idx, h in enumerate(actual_h)}
    new_row = [""] * len(actual_h)
    today_str = datetime.date.today().strftime("%Y-%m-%d")

    if "학생ID" in h_map:
        new_row[h_map["학생ID"]] = f"S{current_year[2:]}-{str(uuid.uuid4())[:4].upper()}"
    if "이름" in h_map:
        new_row[h_map["이름"]] = clean_nm
    for c_key in ["학년(담임)", "반"]:
        if c_key in h_map:
            new_row[h_map[c_key]] = clean_cls
    if "생년월일" in h_map:
        new_row[h_map["생년월일"]] = safe_str(birth_str)
    if "구분" in h_map:
        new_row[h_map["구분"]] = safe_str(gubun) or "학생"
    if "학교상태" in h_map:
        new_row[h_map["학교상태"]] = safe_str(gubun) or "학생"
    if "등록일" in h_map:
        new_row[h_map["등록일"]] = safe_str(reg_date_str) or today_str
    if "변동일" in h_map and is_inactive_flag:
        new_row[h_map["변동일"]] = today_str
    if "학교" in h_map:
        new_row[h_map["학교"]] = safe_str(school)
    if "비고1" in h_map:
        new_row[h_map["비고1"]] = safe_str(memo1)
    if "비고2" in h_map:
        new_row[h_map["비고2"]] = safe_str(memo2)
    if "비고" in h_map:
        new_row[h_map["비고"]] = safe_str(memo1)
    if "사진" in h_map:
        new_row[h_map["사진"]] = p_url

    ws_target.append_row(new_row)

def get_all_data(year_str: str):
    sheet_id = YEAR_CONFIG[year_str]["sheet_id"]
    try:
        worksheets = get_worksheets_for_sheet(sheet_id)
        values_list = fetch_sheet_values_by_id(sheet_id)
        dfs = []
        for vals in values_list:
            clean_cols = [str(c).strip() for c in vals[0]] if len(vals) > 0 else []
            df_temp = pd.DataFrame(vals[1:], columns=clean_cols) if len(vals) > 1 else pd.DataFrame(columns=clean_cols)
            if not df_temp.empty:
                df_temp["sheet_row"] = range(2, len(df_temp) + 2)
            dfs.append(df_temp)
        df_m, df_a, df_s, df_r, df_in, df_out, df_p, df_b = dfs

        if not df_m.empty and "이름" in df_m.columns:
            df_m = df_m[df_m["이름"].astype(str).str.strip() != ""]
            df_m = df_m[~df_m["이름"].isin(["None", "nan", ""])]

        if not df_m.empty:
            if "구분" not in df_m.columns:
                if "학교상태" in df_m.columns:
                    df_m["구분"] = df_m["학교상태"]
                elif "상태" in df_m.columns:
                    df_m["구분"] = df_m["상태"]
                else:
                    df_m["구분"] = "학생"
            df_m["구분"] = df_m.apply(get_gubun_value, axis=1)
            if "비고1" not in df_m.columns:
                df_m["비고1"] = df_m.get("비고", "")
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
        st.error(f"❌ {year_str}년 시트 로딩 오류: {e}")
        return (None, pd.DataFrame(), []) + (None, pd.DataFrame()) * 7

ws, df, headers, ws_act, df_act, ws_stat, df_stat, ws_r, df_r, ws_in, df_in, ws_out, df_out, ws_p, df_p, ws_b, df_b = get_all_data(current_year)

# ==========================================
# 5. 사이드바 (권한별 메뉴 필터링)
# ==========================================
all_menu_options = [
    "🏫 반", "✅ 출석", "📋 교적부 관리", "🌱 새친구", "🎂 생일",
    "🙏 기도순서", "📝 주보", "⚙️ 행사", "📊 통계", "🧾 비용집행관리", "💰 교사 회비 사용내역"
]
menu_options = all_menu_options if is_admin_user else [m for m in all_menu_options if m not in FINANCE_MENUS]

if st.session_state["current_menu"] not in menu_options:
    st.session_state["current_menu"] = "🏫 반"

with st.sidebar:
    role_badge_txt = "관리자" if is_admin_user else "일반사용자"
    st.markdown(f"### 🌱 {current_year} 슈팅스타 ({role_badge_txt})")
    render_year_switcher("side")
    st.caption(f"동기화: `{st.session_state['last_sync_time']}` | 배율: `{font_px / 16:.1f}x`")
    col_s1, col_s2, col_s3 = st.columns([2, 1, 1], gap="small")
    if col_s1.button("🔄 동기화", help="구글 시트 수정사항 즉시 반영", use_container_width=True):
        force_refresh_data()
    if col_s2.button("-", help="글자 작게", use_container_width=True):
        st.session_state["base_font_size"] = max(14.0, round(float(st.session_state["base_font_size"]) - 1.5, 1))
        st.rerun()
    if col_s3.button("+", help="글자 크게", use_container_width=True):
        st.session_state["base_font_size"] = min(30.0, round(float(st.session_state["base_font_size"]) + 1.5, 1))
        st.rerun()
    st.divider()

    idx = menu_options.index(st.session_state["current_menu"]) if st.session_state["current_menu"] in menu_options else 0
    selected_menu = st.radio("📌 메뉴 선택", menu_options, index=idx, key="menu_radio")
    if selected_menu != st.session_state["current_menu"]:
        st.session_state["current_menu"] = selected_menu
        st.rerun()

if df is None or df.empty:
    st.warning(f"⚠️ **{current_year}년** `교적부` 데이터가 비어 있거나 시트 공유 권한을 확인해야 합니다.")
    st.info(
        f"• 시트 주소: https://docs.google.com/spreadsheets/d/{ACTIVE_SHEET_ID}/edit\n"
        f"• 시트 우측 상단 **[공유]**에서 서비스 계정 이메일을 **편집자**로 추가한 뒤 **[🔄 동기화]**를 눌러주세요."
    )
    if st.button("🔄 지금 다시 불러오기", type="primary"):
        force_refresh_data()
    st.stop()

class_col = "학년(담임)" if "학년(담임)" in df.columns else ("반" if "반" in df.columns else "")
if not class_col:
    df["학년(담임)"] = "미배정"
    class_col = "학년(담임)"

status_col = "구분" if "구분" in df.columns else ("학교상태" if "학교상태" in df.columns else "상태")
req_cols = [
    "학생ID", "학년(담임)", "이름", "생년월일", "구분",
    "등록일", "변동일", "학교", "부모(아빠/엄마)", "연락처", "주소",
    "비고1", "비고2"
]
available_cols = [c for c in req_cols if c in df.columns]

base_class_choices = sorted(
    list({safe_str(c) for c in df[class_col].dropna() if safe_str(c)} | set(DEFAULT_CLASS_TEMPLATES)),
    key=class_sort_key,
)

df["role"] = df.apply(get_role, axis=1)
df["role_label"] = df.apply(normalize_role_label, axis=1)
df["is_inactive"] = df.apply(is_inactive_row, axis=1)
df["inactive_text"] = df.apply(get_inactive_display_text, axis=1)
df["is_new_friend"] = df.apply(is_new_friend_row, axis=1)
df["combined_memo"] = df.apply(get_combined_memo, axis=1)

active_students = df[(df["role"] == "student") & (~df["is_inactive"])]
st_count = len(active_students[~active_students["is_new_friend"]])
new_count = len(active_students[active_students["is_new_friend"]])

active_staff = df[(df["role"].isin(["teacher", "pastor"])) & (~df["is_inactive"])]
tc_count = len(active_staff[active_staff["role"] == "teacher"])
ps_count = len(active_staff[active_staff["role"] == "pastor"])

inactive_df = df[df["is_inactive"]]
total_inact = len(inactive_df)
active_sum_calc = len(df) - total_inact

weeks_list = [f"{i}주" for i in range(1, 53)]
custom_dates_list = [str(h) for h in headers if re.match(r"^\d{4}-\d{2}-\d{2}$", str(h))]
week_display_map = {f"{i}주": format_week_display(f"{i}주") for i in range(1, 53)}
for cd in custom_dates_list:
    week_display_map[cd] = f"📅 {cd} (수기입력)"
extended_weeks_list = weeks_list + sorted(custom_dates_list, reverse=True) + ["✏️ 직접 입력 (새 날짜)"]

# ==========================================
# 6. 다이얼로그 (저장 시 완료 표시 후 팝업 닫힘 및 전 화면 복귀)
# ==========================================
@st.dialog("📖 주보 보기", width="large")
def view_bulletin_dialog(w_str, d_str, row_data):
    st.markdown(f"<h3 style='color:#0366d6; text-align:center;'>{current_year}년 {w_str} ({d_str}) 주보</h3>", unsafe_allow_html=True)
    memo = safe_str(row_data.get("비고", ""))
    if memo:
        st.info(f"📝 비고: {memo}")
    img1 = normalize_media_url(row_data.get("주보이미지1", ""))
    img2 = normalize_media_url(row_data.get("주보이미지2", ""))
    t1, t2 = st.tabs(["앞면 (1쪽)", "뒷면 (2쪽)"])
    with t1:
        if img1.startswith("http"):
            st.markdown(f"<img src='{img1}' class='media-thumb' style='max-height:70vh; margin:auto; display:block;'>", unsafe_allow_html=True)
        else:
            st.write("등록된 앞면 이미지가 없습니다.")
    with t2:
        if img2.startswith("http"):
            st.markdown(f"<img src='{img2}' class='media-thumb' style='max-height:70vh; margin:auto; display:block;'>", unsafe_allow_html=True)
        else:
            st.write("등록된 뒷면 이미지가 없습니다.")

@st.dialog("📝 주보 등록/수정 관리")
def manage_bulletin_dialog(w_str, d_str):
    st.markdown(f"<h4 style='color:#0366d6; text-align:center;'>{current_year}년 {w_str} ({d_str}) 주보 설정</h4>", unsafe_allow_html=True)
    existing_data = df_b[df_b["주차"] == w_str] if not df_b.empty and "주차" in df_b.columns else pd.DataFrame()
    old_img1 = safe_str(existing_data.iloc[0].get("주보이미지1", "")) if not existing_data.empty else ""
    old_img2 = safe_str(existing_data.iloc[0].get("주보이미지2", "")) if not existing_data.empty else ""

    camera_direction_controls(f"bul_{current_year}_{w_str}")

    with st.form(f"bulletin_form_{current_year}_{w_str}"):
        memo = st.text_input("📝 비고", value=safe_str(existing_data.iloc[0].get("비고", "")) if not existing_data.empty else "")
        u1, c1_cam = st.columns(2, gap="small")
        f_img1 = u1.file_uploader("앞면 파일/앨범", type=["png", "jpg", "jpeg", "webp"], key=f"b1_f_{w_str}")
        cam_img1 = c1_cam.camera_input("앞면 카메라", key=f"b1_c_{w_str}")

        u2, c2_cam = st.columns(2, gap="small")
        f_img2 = u2.file_uploader("뒷면 파일/앨범", type=["png", "jpg", "jpeg", "webp"], key=f"b2_f_{w_str}")
        cam_img2 = c2_cam.camera_input("뒷면 카메라", key=f"b2_c_{w_str}")

        sel_img1 = resolve_media_source(f_img1, cam_img1)
        sel_img2 = resolve_media_source(f_img2, cam_img2)

        if st.form_submit_button("💾 주보 저장", type="primary", use_container_width=True):
            with st.spinner("저장 중..."):
                url1 = old_img1
                if sel_img1:
                    up1 = upload_photo(sel_img1, f"{current_year}_주보_{w_str}_1")
                    if up1:
                        url1 = up1
                url2 = old_img2
                if sel_img2:
                    up2 = upload_photo(sel_img2, f"{current_year}_주보_{w_str}_2")
                    if up2:
                        url2 = up2
                now_str = str(datetime.datetime.now())
                if not existing_data.empty:
                    row_idx = int(existing_data.iloc[0]["sheet_row"])
                    chunked_update(ws_b, [
                        gspread.Cell(row_idx, 3, url1),
                        gspread.Cell(row_idx, 4, url2),
                        gspread.Cell(row_idx, 5, memo),
                        gspread.Cell(row_idx, 6, now_str),
                    ])
                else:
                    ws_b.append_row([w_str, d_str, url1, url2, memo, now_str])
            finish_and_return(f"✅ {w_str} 주보 저장 완료!", "b_sub", "👀 보기")

    if not existing_data.empty and st.button("🚨 주보 삭제", use_container_width=True):
        ws_b.delete_rows(int(existing_data.iloc[0]["sheet_row"]))
        finish_and_return(f"🗑️ {w_str} 주보 삭제 완료!", "b_sub", "👀 보기")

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
        c1.markdown(f"**이름:** {safe_str(target_dict.get('이름', ''))}")
        c2.markdown(f"**학년(담임):** {safe_str(target_dict.get(class_col, ''))}")
        c1.markdown(f"**구분:** {get_gubun_value(target_dict)}")
        c2.markdown(f"**생년월일:** {safe_str(target_dict.get('생년월일', ''))}")
        c1.markdown(f"**학교:** {safe_str(target_dict.get('학교', ''))}")
        c2.markdown(f"**연락처:** {safe_str(target_dict.get('연락처', ''))}")
        c1.markdown(f"**등록일:** {safe_str(target_dict.get('등록일', ''))}")
        c2.markdown(f"**변동일:** {safe_str(target_dict.get('변동일', '')) or '-'}")
        st.markdown(f"**부모(아빠/엄마):** {safe_str(target_dict.get('부모(아빠/엄마)', ''))}")
        st.markdown(f"**주소:** {safe_str(target_dict.get('주소', ''))}")
        st.markdown(f"**비고1:** {get_memo1(target_dict)}")
        st.markdown(f"**비고2 (특이사항):** {get_memo2(target_dict)}")

    with tab_edit:
        cur_c = safe_str(target_dict.get(class_col, ""))
        sel_c_opts = base_class_choices + ["✏️ 직접 입력"]
        def_idx = sel_c_opts.index(cur_c) if cur_c in sel_c_opts else len(sel_c_opts) - 1

        cur_gubun = get_gubun_value(target_dict)
        is_already_inact = is_inactive_row(target_dict)
        cur_inact_reason = get_inactive_display_text(target_dict)

        gubun_choices = ["학생", "새친구", "선생님", "목사님", "전도사님", "비활성화 (직접입력)"]
        g_idx = 5 if is_already_inact else (gubun_choices.index(cur_gubun) if cur_gubun in gubun_choices else 0)

        camera_direction_controls(f"edit_m_{target_dict['sheet_row']}")

        with st.form("modal_edit_form"):
            e_name = st.text_input("이름", value=safe_str(target_dict.get("이름", "")))
            chosen_c = st.selectbox("학년(담임) 선택", sel_c_opts, index=def_idx)
            custom_c = st.text_input("학년(담임) 직접 입력", value=cur_c if chosen_c == "✏️ 직접 입력" else "")
            e_class = custom_c.strip() if chosen_c == "✏️ 직접 입력" else chosen_c

            chosen_g = st.selectbox("구분 / 비활성화", gubun_choices, index=g_idx)
            inact_direct_input = st.text_input(
                "비활성화 사유 직접 입력 (선택 시 사진 밑에 표시 & 비활성 처리)",
                value=cur_inact_reason if is_already_inact else "",
                placeholder="예: 이사, 졸업, 안나옴, 타교회 이동 등",
            )

            bd_val = parse_date_safe(safe_str(target_dict.get("생년월일", "")))
            e_birth = st.date_input("생년월일", value=bd_val, min_value=datetime.date(1900, 1, 1)).strftime("%Y-%m-%d")
            e_reg = st.text_input("등록일 (YYYY-MM-DD)", value=safe_str(target_dict.get("등록일", "")))
            e_change = st.text_input(
                "변동일 (YYYY-MM-DD)",
                value=safe_str(target_dict.get("변동일", "")) or (datetime.date.today().strftime("%Y-%m-%d") if (chosen_g == "비활성화 (직접입력)" or inact_direct_input.strip()) else ""),
            )
            e_school = st.text_input("학교", value=safe_str(target_dict.get("학교", "")))
            e_phone = st.text_input("연락처", value=safe_str(target_dict.get("연락처", "")))
            e_parents = st.text_input("부모(아빠/엄마)", value=safe_str(target_dict.get("부모(아빠/엄마)", "")))
            e_addr = st.text_input("주소", value=safe_str(target_dict.get("주소", "")))
            e_memo1 = st.text_area("비고1", value=get_memo1(target_dict))
            e_memo2 = st.text_area("비고2 (특이사항)", value=get_memo2(target_dict))

            p_col1, p_col2 = st.columns(2, gap="small")
            f_photo = p_col1.file_uploader("사진 파일/앨범", type=["png", "jpg", "jpeg", "webp"], key="edit_m_f")
            cam_photo = p_col2.camera_input("카메라로 촬영", key="edit_m_c")
            e_photo = resolve_media_source(f_photo, cam_photo)

            if st.form_submit_button("💾 저장", type="primary", use_container_width=True):
                with st.spinner("저장 중..."):
                    p_url = safe_str(target_dict.get("사진", ""))
                    if e_photo:
                        up_p = upload_photo(e_photo, e_name)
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
                    actual_headers = [str(h).strip() for h in ws.row_values(1)]
                    needed_cols = ["구분", "비고1", "비고2", "사진"]
                    missing_cols = [nc for nc in needed_cols if nc not in actual_headers]
                    if missing_cols:
                        start_col = len(actual_headers) + 1
                        h_cells = []
                        for idx_m, mc in enumerate(missing_cols):
                            actual_headers.append(mc)
                            h_cells.append(gspread.Cell(1, start_col + idx_m, mc))
                        try:
                            chunked_update(ws, h_cells)
                        except Exception:
                            ws.add_cols(5)
                            chunked_update(ws, h_cells)

                    update_map = {
                        "이름": e_name,
                        "학년(담임)": e_class,
                        "반": e_class,
                        "생년월일": e_birth,
                        "구분": e_gubun,
                        "학교상태": e_gubun,
                        "등록일": e_reg,
                        "변동일": e_change,
                        "학교": e_school,
                        "부모(아빠/엄마)": e_parents,
                        "연락처": e_phone,
                        "주소": e_addr,
                        "비고1": e_memo1,
                        "비고2": e_memo2,
                        "비고": e_memo1,
                        "사진": p_url,
                    }
                    cells_to_update = [
                        gspread.Cell(r_idx, actual_headers.index(k) + 1, str(v))
                        for k, v in update_map.items()
                        if k in actual_headers
                    ]
                    if cells_to_update:
                        chunked_update(ws, cells_to_update)
                finish_and_return(f"✅ '{e_name}' 정보가 저장되었습니다.")

    with tab_del:
        t_name = safe_str(target_dict.get("이름", ""))
        t_class = safe_str(target_dict.get(class_col, ""))
        st.warning(f"⚠️ **'{t_name}' ({t_class})** 님을 교적부에서 영구 삭제합니다. (단순 미출석·이사는 '수정' 탭에서 비활성화를 권장합니다.)")
        confirm_del = st.checkbox("위 인원을 교적부에서 삭제하는 것에 동의합니다.", key=f"chk_del_{target_dict['sheet_row']}")
        if st.button("🗑️ 인원 완전 삭제", type="primary", disabled=not confirm_del, use_container_width=True):
            with st.spinner("삭제 중..."):
                ws.delete_rows(int(target_dict["sheet_row"]))
            finish_and_return(f"🗑️ '{t_name}' 님이 삭제되었습니다.")

# ==========================================
# 7. 메인 화면 렌더링 (접속 연도 및 권한 표시)
# ==========================================
권한_표시 = "관리자 (전체 메뉴)" if is_admin_user else "일반사용자"
st.markdown(
    f"""
    <div class="year-banner">
        <div><strong>📌 {current_year}년 슈팅스타 유년부</strong> <span style="color:#555;">(기준일: {start_date})</span></div>
        <div style="color:#0366d6; font-weight:700;">권한: {권한_표시}</div>
    </div>
    """,
    unsafe_allow_html=True,
)

if st.session_state["current_menu"] == "🏫 반":
    st.markdown(
        f"""
        <div style="color:#222; background-color:#f8f9fa; padding:12px 14px; border-radius:10px; border:1px solid #dce4ec; margin-bottom:12px; display:flex; flex-wrap:wrap; gap:10px; justify-content:center;">
            <strong style="color:#0366d6;">📊 {current_year} 현황</strong>
            <span>학생: <b>{st_count + new_count}</b>명 (새친구 {new_count})</span> |
            <span>선생님·교역자: <b>{tc_count + ps_count}</b>명</span> |
            <span>비활성: <b>{total_inact}</b>명</span> |
            <strong style="color:#d32f2f;">활동 총합: {active_sum_calc}명</strong>
        </div>
        """,
        unsafe_allow_html=True,
    )

    col_h1, col_h2 = st.columns([3, 1], gap="small")
    col_h1.subheader("🏫 반별 명단 및 반편성")
    col_h2.button("✅ 출석체크", type="primary", use_container_width=True, on_click=switch_menu_callback, args=("✅ 출석", "전체보기"))

    fc1, fc2, fc3 = st.columns([2, 1.5, 1.5], gap="small")
    search_query = fc1.text_input("🔍 이름/비고 검색", placeholder="이름, 학교, 비고1, 특이사항 검색")
    class_filter_opts = ["전체반"] + sorted([str(c) for c in df[class_col].unique() if safe_str(c)], key=class_sort_key)
    sel_class_view = fc2.selectbox("반 선택", class_filter_opts)
    show_inactive_class = fc3.toggle("비활성 인원 표시", value=True)

    with st.expander("🛠️ 반편성 선택입력 / 일괄 변경 (1~4반 지원)"):
        st.caption("반 편성이 확정되면 대상 인원을 고른 뒤 반(1-1~1-4, 2-1~2-4, 3-1~3-4 등)을 한 번에 지정할 수 있습니다.")
        all_names_opts = df.apply(lambda r: f"[{safe_str(r.get(class_col, ''))}] {safe_str(r.get('이름', ''))} ({r['role_label']}) (행:{r['sheet_row']})", axis=1).tolist()
        selected_targets = st.multiselect("대상 선택", all_names_opts)
        bc1, bc2 = st.columns([2, 2], gap="small")
        target_class_choice = bc1.selectbox("배정 반 선택", base_class_choices + ["✏️ 직접 입력"])
        new_class_text = bc2.text_input("새 반/담임 입력", placeholder="예: 1-4 (홍길동)")
        final_target_class = new_class_text.strip() if target_class_choice == "✏️ 직접 입력" else target_class_choice

        if st.button("📌 선택 인원 반편성 적용", type="primary"):
            if not selected_targets or not final_target_class:
                st.error("대상 인원과 배정할 반을 입력해주세요.")
            else:
                with st.spinner("반편성 반영 중..."):
                    actual_headers = [str(h).strip() for h in ws.row_values(1)]
                    cells_upd = []
                    for label_str in selected_targets:
                        m_row = re.search(r"\(행:(\d+)\)$", label_str)
                        if m_row:
                            r_i = int(m_row.group(1))
                            for c_k in ["학년(담임)", "반"]:
                                if c_k in actual_headers:
                                    cells_upd.append(gspread.Cell(r_i, actual_headers.index(c_k) + 1, final_target_class))
                    if cells_upd:
                        chunked_update(ws, cells_upd)
                finish_and_return(f"✅ {len(selected_targets)}명 → '{final_target_class}' 반편성 완료!")

    all_classes = sorted([c for c in df[class_col].unique() if safe_str(c)], key=class_sort_key)
    if sel_class_view != "전체반":
        all_classes = [sel_class_view]

    for c_name in all_classes:
        group = df[df[class_col] == c_name].copy()
        if not show_inactive_class:
            group = group[~group["is_inactive"]]
        if search_query:
            q = search_query.strip()
            group = group[
                group["이름"].astype(str).str.contains(q, case=False, na=False)
                | group["combined_memo"].astype(str).str.contains(q, case=False, na=False)
                | group.get("학교", pd.Series([""] * len(group))).astype(str).str.contains(q, case=False, na=False)
            ]
        if group.empty:
            continue

        def get_sort_key(row):
            if row["is_inactive"]:
                return 100
            if row["role"] in ["teacher", "pastor"]:
                return get_teacher_rank(row["이름"], row["combined_memo"])
            if row["is_new_friend"]:
                return 60
            return 80

        group["sort_key"] = group.apply(get_sort_key, axis=1)
        group = group.sort_values(by=["sort_key", "이름"])
        active_in_group = len(group[~group["is_inactive"]])

        with st.container(border=True):
            st.markdown(f"<h4 style='color:#0366d6; border-bottom:1px solid #eee; margin-bottom:10px; padding-bottom:4px;'>{c_name} (활성 {active_in_group}명)</h4>", unsafe_allow_html=True)

            students_list = list(group.iterrows())
            for i in range(0, len(students_list), 3):
                cols = st.columns(3, gap="small")
                for j in range(3):
                    if i + j < len(students_list):
                        _, r = students_list[i + j]
                        inact_flag = r["is_inactive"]
                        inact_reason_disp = r["inactive_text"]
                        r_label = r["role_label"]
                        icon = "🚫" if inact_flag else ("✝️" if r["role"] == "pastor" else "🧑‍🏫" if r["role"] == "teacher" else "🌱" if r["is_new_friend"] else "👤")
                        p_url = normalize_media_url(r.get("사진", ""))

                        name_html = f"<del style='color:#888; font-weight:700;'>{r['이름']}</del>" if inact_flag else f"<b style='font-size:1.15rem;'>{r['이름']}</b>"
                        role_tag = f"<span style='font-size:0.82rem; color:#0366d6;'>({r_label})</span>" if (not inact_flag and r_label != "학생") else ""
                        under_photo_html = f"<div class='photo-under-badge'>{inact_reason_disp}</div>" if inact_flag else ""

                        with cols[j]:
                            with st.container(border=True):
                                st.markdown('<div class="compact-member-card"></div>', unsafe_allow_html=True)
                                c_photo, c_body = st.columns([1.4, 4.6], gap="small")
                                with c_photo:
                                    if p_url.startswith("http"):
                                        avatar_html = f'<img src="{p_url}" loading="lazy" class="simple-avatar">'
                                    else:
                                        avatar_html = f'<div class="simple-avatar-icon">{icon}</div>'
                                    st.markdown(f"<div class='member-photo-col'>{avatar_html}{under_photo_html}</div>", unsafe_allow_html=True)

                                with c_body:
                                    b_left, b_act = st.columns([4.1, 1.0], gap="small")
                                    b_left.markdown(f"<div class='member-name-wrap'>{name_html}{role_tag}</div>", unsafe_allow_html=True)
                                    if b_act.button("✏️", key=f"btn_dtl_{current_year}_{r['sheet_row']}", help="수정 및 상세", use_container_width=True):
                                        edit_student_dialog(r.to_dict())

            with st.expander(f"➕ '{c_name}' 새친구 빠른 추가"):
                with st.form(f"qa_{current_year}_{c_name.replace(' ', '_')}"):
                    col_n, col_b = st.columns([3, 2], gap="small")
                    new_n = col_n.text_input("이름", placeholder="새친구 이름 입력", label_visibility="collapsed")
                    new_bd = col_b.date_input("생일", value=datetime.date(2020, 1, 1), min_value=datetime.date(1950, 1, 1), label_visibility="collapsed").strftime("%Y-%m-%d")
                    if st.form_submit_button("등록"):
                        if not new_n.strip():
                            st.error("이름을 입력해주세요.")
                        else:
                            with st.spinner("등록 중..."):
                                append_member_record(
                                    ws_target=ws,
                                    sheet_headers=headers,
                                    name=new_n,
                                    class_name=c_name,
                                    gubun="새친구",
                                    birth_str=new_bd,
                                )
                            finish_and_return(f"✅ '{new_n.strip()}' 님이 {c_name} 새친구로 등록되었습니다.")

elif st.session_state["current_menu"] == "✅ 출석":
    st.subheader(f"✅ {current_year}년 주간 출석 체크")
    class_filter_att_opts = ["전체보기"] + sorted([str(c) for c in df[class_col].unique() if safe_str(c)], key=class_sort_key)
    focus_c = st.session_state.get("att_focus_class", "전체보기")
    def_class_idx = class_filter_att_opts.index(focus_c) if focus_c in class_filter_att_opts else 0

    with st.container(border=True):
        c1, c2 = st.columns(2, gap="small")
        with c1:
            sel_w_raw = st.selectbox(
                "출석 주차 / 기준일",
                extended_weeks_list,
                index=max(0, min(51, datetime.date.today().isocalendar()[1] - 1)),
                format_func=lambda x: week_display_map.get(x, x),
            )
            if sel_w_raw == "✏️ 직접 입력 (새 날짜)":
                target_date = st.date_input("새로운 날짜 선택", datetime.date.today())
                sel_w = target_date.strftime("%Y-%m-%d")
            else:
                sel_w = sel_w_raw
                target_date = get_date_from_week_str(sel_w)
        with c2:
            sel_class = st.selectbox("반 필터", class_filter_att_opts, index=def_class_idx)
            st.session_state["att_focus_class"] = sel_class
            show_inactive = st.checkbox("👀 비활성 포함 전체명단 표시")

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
            saved_guest = parse_int_safe(match.iloc[0].get("추가", match.iloc[0].get("새친구/추가예배", 0)))
            saved_event = safe_str(match.iloc[0].get("행사명", ""))
            saved_note = safe_str(match.iloc[0].get("비고", match.iloc[0].get("내용(비고)", "")))

    st.markdown("#### 📊 실시간 출석 현황")
    cs1, cs2, cs3, cs4 = st.columns(4, gap="small")
    cs1.metric(f"학생 출석 (재적 {len(ui_s_df)})", f"{s_p}명")
    cs2.metric(f"선생님·교역자 출석 (재적 {len(ui_t_df)})", f"{t_p}명")
    cs3.metric("유년부 합계", f"{s_p + saved_guest}명")
    cs4.metric("전체 총합", f"{s_p + saved_guest + t_p}명")

    with st.expander("🛠️ 추가 입력 (행사명 / 추가인원 / 비고)", expanded=bool(saved_event or saved_note or saved_guest)):
        c_e1, c_e2, c_e3 = st.columns([1, 2, 2], gap="small")
        guest_in = c_e1.number_input("🎉 추가 인원", min_value=0, value=saved_guest)
        event_text = c_e2.text_input("📢 행사명", value=saved_event, placeholder="예: 여름성경학교")
        custom_note = c_e3.text_input("📝 비고", value=saved_note)
        is_skip = st.toggle("⚠️ 예배 휴강/전체 결석 처리")

    with st.form(f"att_toggle_form_{current_year}"):
        new_att = {}
        if not is_skip:
            grouped = att_df.sort_values(by=["이름"]).groupby(class_col)
            for c_name in sorted(grouped.groups.keys(), key=class_sort_key):
                st.markdown(f"<div class='class-header'>🏷️ {c_name}</div>", unsafe_allow_html=True)
                students_list = list(grouped.get_group(c_name).iterrows())
                for i in range(0, len(students_list), 3):
                    cols = st.columns(3, gap="small")
                    for j in range(3):
                        if i + j < len(students_list):
                            _, row = students_list[i + j]
                            inact_f = row["is_inactive"]
                            inact_reason_disp = row["inactive_text"]
                            icon = "🚫" if inact_f else ("✝️" if row["role"] == "pastor" else "🧑‍🏫" if row["role"] == "teacher" else "🌱" if row["is_new_friend"] else "👤")
                            p_url = normalize_media_url(row.get("사진", ""))
                            under_photo_html = f"<div class='photo-under-badge'>{inact_reason_disp}</div>" if inact_f else ""

                            with cols[j]:
                                with st.container(border=True):
                                    st.markdown('<div class="compact-member-card attendance-card"></div>', unsafe_allow_html=True)
                                    c_img, c_tgl = st.columns([1.4, 4.6], gap="small")
                                    with c_img:
                                        if p_url.startswith("http"):
                                            av_html = f'<img src="{p_url}" loading="lazy" class="simple-avatar">'
                                        else:
                                            av_html = f'<div class="simple-avatar-icon">{icon}</div>'
                                        st.markdown(f"<div class='member-photo-col'>{av_html}{under_photo_html}</div>", unsafe_allow_html=True)
                                    with c_tgl:
                                        is_on = str(row.get(sel_w, "")).strip() == "1"
                                        new_att[str(row["sheet_row"])] = st.toggle(row["이름"], value=is_on, key=f"tgl_{current_year}_{row['sheet_row']}_{sel_w}")

        if st.form_submit_button("💾 출석 저장 및 통계 반영", type="primary", use_container_width=True):
            with st.spinner("저장 중..."):
                actual_h = [str(h).strip() for h in ws.row_values(1)]
                target_c = actual_h.index(sel_w) + 1 if sel_w in actual_h else len(actual_h) + 1
                if sel_w not in actual_h:
                    try:
                        ws.update_cell(1, target_c, sel_w)
                    except Exception:
                        ws.add_cols(10)
                        ws.update_cell(1, target_c, sel_w)

                final_s_p, final_t_p = 0, 0
                cells_to_update = []
                if not is_skip:
                    for r_str, v in new_att.items():
                        row_data = att_df[att_df["sheet_row"] == int(r_str)]
                        if not row_data.empty and v:
                            if row_data.iloc[0]["role"] == "student":
                                final_s_p += 1
                            else:
                                final_t_p += 1
                    for r_str, v in new_att.items():
                        cells_to_update.append(gspread.Cell(int(r_str), target_c, "1" if v else ""))
                    if cells_to_update:
                        chunked_update(ws, cells_to_update)

                save_s_p, save_t_p = (0, 0) if is_skip else (final_s_p, final_t_p)
                valid_df = df[df.apply(lambda r: is_enrolled_at_date(r, target_date), axis=1)].copy()
                student_count = len(valid_df[valid_df["role"] == "student"])
                teacher_count = len(valid_df[valid_df["role"].isin(["teacher", "pastor"])])

                stat_headers = [str(h).strip() for h in ws_stat.row_values(1)]
                def norm(t): return re.sub(r"\s+", "", str(t))
                h_map = {norm(h): idx for idx, h in enumerate(stat_headers)}

                req_h = ["주차", "행사명", "유년부 재적", "유년부 출석", "추가", "유년부 합계", "교사재적", "교사출석", "총합", "비고", "업데이트일시"]
                missing = [h for h in req_h if norm(h) not in h_map]
                if missing:
                    start_col = len(stat_headers) + 1
                    h_cells = []
                    for idx_m, mh in enumerate(missing):
                        stat_headers.append(mh)
                        h_map[norm(mh)] = len(stat_headers) - 1
                        h_cells.append(gspread.Cell(1, start_col + idx_m, mh))
                    chunked_update(ws_stat, h_cells)

                new_row = [""] * len(stat_headers)
                val_map = {
                    norm("주차"): sel_w,
                    norm("행사명"): event_text,
                    norm("유년부 재적"): student_count,
                    norm("유년부 출석"): save_s_p,
                    norm("추가"): guest_in,
                    norm("유년부 합계"): save_s_p + guest_in,
                    norm("교사재적"): teacher_count,
                    norm("교사출석"): save_t_p,
                    norm("총합"): save_s_p + guest_in + save_t_p,
                    norm("비고"): custom_note,
                    norm("업데이트일시"): str(datetime.datetime.now()),
                }
                for k, v in val_map.items():
                    if k in h_map:
                        new_row[h_map[k]] = v

                match_stat = df_stat[df_stat["주차"] == sel_w] if not df_stat.empty and "주차" in df_stat.columns else pd.DataFrame()
                if not match_stat.empty:
                    row_idx = int(match_stat.iloc[0]["sheet_row"])
                    end_a1 = rowcol_to_a1(row_idx, len(stat_headers))
                    ws_stat.update(f"A{row_idx}:{end_a1}", [new_row])
                else:
                    ws_stat.append_row(new_row)
            finish_and_return(f"✅ {sel_w} 출석 및 통계가 저장되었습니다.")

elif st.session_state["current_menu"] == "📋 교적부 관리":
    st.subheader(f"📋 {current_year}년 교적부 관리")
    m_opts = ["👀 전체보기", "➕ 인원추가"]
    m_sub_val = st.radio("메뉴", m_opts, index=m_opts.index(st.session_state["m_sub"]), horizontal=True, label_visibility="collapsed", key="m_sub_radio")
    if m_sub_val != st.session_state["m_sub"]:
        st.session_state["m_sub"] = m_sub_val
        st.rerun()

    if st.session_state["m_sub"] == "👀 전체보기":
        matched_cnt = int((df["사진"].apply(lambda x: safe_str(x).startswith("http"))).sum()) if "사진" in df.columns else 0
        c_info_p, c_btn_p = st.columns([3, 1], gap="small")
        c_info_p.info(f"🖼️ 기존 사진 연결 현황: 총 {len(df)}명 중 **{matched_cnt}명** 연결됨")
        if c_btn_p.button("💾 기존 사진 시트에 반영", use_container_width=True):
            with st.spinner("연결된 사진 URL을 구글 시트에 저장 중..."):
                actual_h = [str(h).strip() for h in ws.row_values(1)]
                if "사진" not in actual_h:
                    try:
                        ws.update_cell(1, len(actual_h) + 1, "사진")
                    except Exception:
                        ws.add_cols(5)
                        ws.update_cell(1, len(actual_h) + 1, "사진")
                    actual_h.append("사진")
                p_col_idx = actual_h.index("사진") + 1
                cells_p = [
                    gspread.Cell(int(r_item["sheet_row"]), p_col_idx, safe_str(r_item.get("사진", "")))
                    for _, r_item in df.iterrows()
                    if safe_str(r_item.get("사진", "")).startswith("http")
                ]
                chunked_update(ws, cells_p)
            finish_and_return(f"✅ {len(cells_p)}명의 사진 URL을 시트에 반영했습니다.")

        st.dataframe(df[available_cols], use_container_width=True, hide_index=True)

    elif st.session_state["m_sub"] == "➕ 인원추가":
        st.markdown("##### ✨ 새 인원 / 선생님 등록 (생일 즉시 입력 가능)")
        camera_direction_controls(f"add_m_{current_year}")

        with st.form(f"add_new_{current_year}"):
            col1, col2 = st.columns(2, gap="small")
            n_name = col1.text_input("이름 (필수)", placeholder="예: 홍길동 / 김선생님")
            gubun_choices_add = ["학생", "새친구", "선생님", "목사님", "전도사님", "비활성화 (직접입력)"]
            n_gubun_sel = col2.selectbox("구분 선택", gubun_choices_add, index=0)

            n_class_sel = col1.selectbox("반/학년 선택 (1~4반 포함)", base_class_choices + ["✏️ 직접 입력"])
            n_class_custom = col2.text_input("반/담임·직책 직접 입력", placeholder="선생님 예: 1-4 담임, 부장, 총무, 회계")
            n_class = n_class_custom.strip() if (n_class_sel == "✏️ 직접 입력" or (n_gubun_sel == "선생님" and n_class_custom.strip())) else n_class_sel

            n_birth = col1.date_input("생년월일", value=datetime.date(1985, 1, 1), min_value=datetime.date(1940, 1, 1), max_value=datetime.date.today()).strftime("%Y-%m-%d")
            n_reg = col2.date_input("등록일자", value=datetime.date.today()).strftime("%Y-%m-%d")

            n_inact_direct = col1.text_input("비활성화 사유 직접 입력", placeholder="비활성화 시 사유 입력")
            n_school = col2.text_input("학교/소속")

            n_memo1 = st.text_input("비고1")
            n_memo2 = st.text_area("비고2 (특이사항)")

            u_col, c_col = st.columns(2, gap="small")
            f_photo = u_col.file_uploader("사진 파일/앨범", type=["png", "jpg", "jpeg", "webp"], key=f"add_m_f_{current_year}")
            cam_photo = c_col.camera_input("카메라로 촬영", key=f"add_m_c_{current_year}")
            n_photo = resolve_media_source(f_photo, cam_photo)

            if st.form_submit_button("✨ 등록하기", type="primary", use_container_width=True):
                if not n_name.strip() or not n_class:
                    st.error("이름과 반/학년(또는 담임·직책)을 입력해주세요.")
                else:
                    with st.spinner("등록 중..."):
                        is_inact_new = (n_gubun_sel == "비활성화 (직접입력)") or bool(n_inact_direct.strip())
                        if is_inact_new:
                            r_txt = n_inact_direct.strip() or "안나옴"
                            final_g = r_txt if r_txt in INACTIVE_REASONS else f"비활성: {r_txt}"
                        else:
                            final_g = n_gubun_sel

                        append_member_record(
                            ws_target=ws,
                            sheet_headers=headers,
                            name=n_name,
                            class_name=n_class,
                            gubun=final_g,
                            birth_str=n_birth,
                            reg_date_str=n_reg,
                            school=n_school,
                            memo1=n_memo1,
                            memo2=n_memo2,
                            photo_file=n_photo,
                            is_inactive_flag=is_inact_new,
                        )
                    finish_and_return(f"✅ '{n_name.strip()}' ({final_g}) 등록 완료!", "m_sub", "👀 전체보기")

elif st.session_state["current_menu"] == "🌱 새친구":
    st.subheader(f"🌱 {current_year}년 새친구 명단")
    news = df[df["is_new_friend"] & (~df["is_inactive"])].copy()
    if not news.empty:
        st.dataframe(news[available_cols], use_container_width=True, hide_index=True)
    else:
        st.info("등록된 새친구가 없습니다.")

elif st.session_state["current_menu"] == "🎂 생일":
    st.subheader(f"🎂 {current_year}년 월별 생일 명단")
    b_map = {i: [] for i in range(1, 13)}
    bd_df = df[~df["is_inactive"]].copy()
    for _, r in bd_df.iterrows():
        b = safe_str(r.get("생년월일", "")).replace(".", "-")
        if "-" in b and len(b.split("-")) == 3:
            try:
                m, d = int(b.split("-")[1]), int(b.split("-")[2])
                if 1 <= m <= 12 and 1 <= d <= 31:
                    b_map[m].append({"name": r["이름"], "class": r.get(class_col, ""), "day": d, "role": r["role"]})
            except Exception:
                pass
    for row_idx in range(4):
        cols = st.columns(3, gap="small")
        for col_idx in range(3):
            m = row_idx * 3 + col_idx + 1
            with cols[col_idx]:
                with st.container(border=True):
                    st.markdown(f"<h4 style='color:#0366d6; margin-bottom:0px;'>📅 {m}월</h4>", unsafe_allow_html=True)
                    st.divider()
                    month_data = b_map[m]
                    if month_data:
                        for p in sorted(month_data, key=lambda x: x["day"]):
                            if p["role"] == "pastor":
                                n_disp = f"<span style='color:#2E7D32;'>✝️ <b>{p['name']}</b></span>"
                            elif p["role"] == "teacher":
                                n_disp = f"<span style='color:#E91E63;'>🧑‍🏫 <b>{p['name']}</b></span>"
                            else:
                                n_disp = f"<span>🎈 <b>{p['name']}</b></span>"
                            c_only = safe_str(p["class"]).split("(")[0].strip()
                            st.markdown(f"<div style='display:flex; justify-content:space-between; margin-bottom:5px;'>{n_disp} <span style='font-size:0.85rem; color:gray;'>({c_only})</span><strong style='color:#e65100;'>{p['day']}일</strong></div>", unsafe_allow_html=True)
                    else:
                        st.markdown("<div style='text-align:center; color:#ccc; padding: 10px 0;'>생일자가 없습니다</div>", unsafe_allow_html=True)

elif st.session_state["current_menu"] == "🙏 기도순서":
    st.subheader(f"🙏 {current_year}년 예배 기도순서")
    if not df_p.empty:
        df_p_calc = df_p.copy()
        df_p_calc["날짜_dt"] = pd.to_datetime(df_p_calc["날짜"], errors="coerce")
        df_p_calc = df_p_calc.sort_values(by="날짜_dt", ascending=True)
        class_mapping = {safe_str(row_m["이름"]).replace(" ", ""): safe_str(row_m.get(class_col, "")) for _, row_m in df.iterrows()}
        df_p_calc["반"] = df_p_calc["이름"].apply(lambda x: class_mapping.get(safe_str(x).replace(" ", ""), "교역자/미등록"))
        df_p_calc["월그룹"] = df_p_calc["날짜_dt"].dt.strftime("%m월")
        unique_months = df_p_calc["월그룹"].dropna().unique()
        if len(unique_months) > 0:
            p_grid = st.columns(min(4, len(unique_months)), gap="small")
            for idx_m, m_val in enumerate(unique_months):
                with p_grid[idx_m % len(p_grid)]:
                    with st.container(border=True):
                        st.markdown(f"<h4 style='color:#0366d6; margin-top:0;'>✨ {m_val}</h4>", unsafe_allow_html=True)
                        st.divider()
                        for _, r_p in df_p_calc[df_p_calc["월그룹"] == m_val].iterrows():
                            d_text = f"{r_p['날짜_dt'].day}일" if pd.notnull(r_p["날짜_dt"]) else safe_str(r_p.get("날짜", ""))
                            st.markdown(f"**{d_text}** : {r_p['이름']} <span style='font-size:0.85rem; color:gray;'>({r_p['반']})</span>", unsafe_allow_html=True)
    else:
        st.info("등록된 기도순서 일정이 없습니다.")

    st.divider()
    p_opts = ["👀 보기", "➕ 등록", "📝 수정", "🚨 삭제"]
    p_sub_val = st.radio("메뉴", p_opts, index=p_opts.index(st.session_state["p_sub"]), horizontal=True, label_visibility="collapsed", key="p_sub_radio")
    if p_sub_val != st.session_state["p_sub"]:
        st.session_state["p_sub"] = p_sub_val
        st.rerun()

    if st.session_state["p_sub"] == "👀 보기" and not df_p.empty:
        st.dataframe(df_p_calc[["날짜", "이름", "반", "비고"]], use_container_width=True, hide_index=True)
    elif st.session_state["p_sub"] == "➕ 등록":
        with st.form(f"add_prayer_{current_year}"):
            new_p_date = st.date_input("기도 일자", datetime.date.today()).strftime("%Y-%m-%d")
            registered_names = sorted(list(df["이름"].dropna().unique()))
            new_p_name = st.selectbox("기도자 선택", registered_names) if registered_names else st.text_input("기도자 이름")
            new_p_memo = st.text_input("비고")
            if st.form_submit_button("💾 저장", type="primary"):
                ws_p.append_row([str(len(df_p) + 1), new_p_date, new_p_name, new_p_memo])
                finish_and_return("✅ 기도순서 기록 완료!", "p_sub", "👀 보기")
    elif st.session_state["p_sub"] == "📝 수정" and not df_p.empty:
        p_options = ["선택"] + df_p.apply(lambda r: f"[{r.get('날짜', '')}] {r.get('이름', '')}", axis=1).tolist()
        sel_p_idx = st.selectbox("수정 대상", range(len(p_options)), format_func=lambda x: p_options[x])
        if sel_p_idx > 0:
            target_p = df_p.iloc[sel_p_idx - 1]
            with st.form(f"edit_prayer_{current_year}"):
                e_p_date = st.date_input("일자", parse_date_safe(target_p.get("날짜", ""))).strftime("%Y-%m-%d")
                e_p_name = st.text_input("기도자", value=safe_str(target_p.get("이름", "")))
                e_p_memo = st.text_input("비고", value=safe_str(target_p.get("비고", "")))
                if st.form_submit_button("수정", type="primary"):
                    r_idx = int(target_p["sheet_row"])
                    chunked_update(ws_p, [gspread.Cell(r_idx, 2, e_p_date), gspread.Cell(r_idx, 3, e_p_name), gspread.Cell(r_idx, 4, e_p_memo)])
                    finish_and_return("✅ 기도순서 수정 완료!", "p_sub", "👀 보기")
    elif st.session_state["p_sub"] == "🚨 삭제" and not df_p.empty:
        p_options = ["선택"] + df_p.apply(lambda r: f"[{r.get('날짜', '')}] {r.get('이름', '')}", axis=1).tolist()
        sel_p_idx = st.selectbox("삭제 대상", range(len(p_options)), format_func=lambda x: p_options[x], key="del_p")
        if st.button("🚨 삭제 실행") and sel_p_idx > 0:
            ws_p.delete_rows(int(df_p.iloc[sel_p_idx - 1]["sheet_row"]))
            finish_and_return("✅ 기도순서 삭제 완료!", "p_sub", "👀 보기")

elif st.session_state["current_menu"] == "📝 주보":
    st.subheader(f"📝 {current_year}년 주보 관리")
    b_opts = ["👀 보기", "⚙️ 등록/수정"]
    b_mode_val = st.radio("작업 모드", b_opts, index=b_opts.index(st.session_state["b_sub"]), horizontal=True, key="b_sub_radio")
    if b_mode_val != st.session_state["b_sub"]:
        st.session_state["b_sub"] = b_mode_val
        st.rerun()
    st.divider()

    for row_idx in range(0, 52, 4):
        b_cols = st.columns(4, gap="small")
        for col_idx in range(4):
            week_num = row_idx + col_idx + 1
            if week_num > 52:
                break
            w_str = f"{week_num}주"
            w_date = start_date + datetime.timedelta(days=(week_num - 1) * 7)
            d_str = w_date.strftime("%m/%d")
            match_b = df_b[df_b["주차"] == w_str] if not df_b.empty and "주차" in df_b.columns else pd.DataFrame()
            is_bulletin_exist = (
                not match_b.empty
                and (safe_str(match_b.iloc[0].get("주보이미지1", "")).startswith("http") or safe_str(match_b.iloc[0].get("주보이미지2", "")).startswith("http"))
            )
            with b_cols[col_idx]:
                lbl = f"✅ {w_str} ({d_str})" if is_bulletin_exist else f"⬜ {w_str} ({d_str})"
                if st.button(lbl, key=f"btn_bulletin_{current_year}_{week_num}", use_container_width=True, type="primary" if is_bulletin_exist else "secondary"):
                    if st.session_state["b_sub"] == "👀 보기":
                        if is_bulletin_exist:
                            view_bulletin_dialog(w_str, d_str, match_b.iloc[0])
                        else:
                            st.warning("아직 등록되지 않았습니다.")
                    else:
                        manage_bulletin_dialog(w_str, w_date.strftime("%Y-%m-%d"))

elif st.session_state["current_menu"] == "⚙️ 행사":
    st.subheader(f"⚙️ {current_year}년 행사 기록")
    e_opts = ["📂 보기 및 PDF", "➕ 등록", "📝 수정", "🚨 삭제"]
    e_sub_val = st.radio("메뉴", e_opts, index=e_opts.index(st.session_state["e_sub"]), horizontal=True, label_visibility="collapsed", key="e_sub_radio")
    if e_sub_val != st.session_state["e_sub"]:
        st.session_state["e_sub"] = e_sub_val
        st.rerun()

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
        if not match.empty:
            return f"{safe_str(match.iloc[0].get('날짜', ''))} | {safe_str(match.iloc[0].get('활동명', ''))}"
        return "알 수 없음"

    if st.session_state["e_sub"] == "📂 보기 및 PDF" and not df_act.empty:
        view_act_df = df_act.copy()
        view_act_df["sort_date"] = pd.to_datetime(view_act_df["날짜"], errors="coerce")
        view_act_df = view_act_df.sort_values(by=["sort_date", "sheet_row"], ascending=[False, False])

        html_event = "<html><head><meta charset='utf-8'><style>body{font-family:sans-serif;} table{width:100%;border-collapse:collapse;} th,td{border:1px solid #ddd;padding:8px;} th{background:#f1f8ff;} img{max-width:320px;height:auto;}</style></head><body>"
        html_event += f"<h2>{current_year}년 행사 기록</h2><table><tr><th>날짜</th><th>행사명</th><th>세부내용</th></tr>"
        for _, r_e in view_act_df.iterrows():
            html_event += f"<tr><td>{safe_str(r_e.get('날짜', ''))}</td><td>{safe_str(r_e.get('활동명', ''))}</td><td>{safe_str(r_e.get('세부내용', ''))}</td></tr>"
        html_event += "</table></body></html>"
        st.download_button("📄 행사 목록 다운로드 (HTML)", data=html_event.encode("utf-8"), file_name=f"{current_year}_행사기록.html", mime="text/html", use_container_width=True)

        for _, row in view_act_df.iterrows():
            with st.expander(f"📅 {safe_str(row.get('날짜', ''))} | {safe_str(row.get('활동명', ''))}"):
                st.write(f"**내용:** {safe_str(row.get('세부내용', ''))}")
                if safe_str(row.get("공지사항", "")):
                    st.markdown(f"**<span style='color:#d32f2f;'>공지:</span>** {safe_str(row.get('공지사항', ''))}", unsafe_allow_html=True)
                v_urls = [get_photo_url_safe(row, i) for i in range(1, 16) if get_photo_url_safe(row, i).startswith("http")]
                if v_urls:
                    parts = ['<div class="media-grid">']
                    for media_url in v_urls:
                        clean_u = normalize_media_url(media_url)
                        if is_video_url(media_url):
                            m_id = re.search(r"/d/([a-zA-Z0-9_-]+)", clean_u) or re.search(r"id=([a-zA-Z0-9_-]+)", clean_u)
                            if m_id:
                                parts.append(f'<div class="video-box"><iframe src="https://drive.google.com/file/d/{m_id.group(1)}/preview" allow="autoplay"></iframe></div>')
                            else:
                                parts.append(f'<div class="video-box"><video src="{clean_u}" controls playsinline preload="metadata"></video></div>')
                        else:
                            parts.append(f'<a href="{clean_u}" target="_blank"><img src="{clean_u}" loading="lazy" class="media-thumb"></a>')
                    parts.append("</div>")
                    st.markdown("".join(parts), unsafe_allow_html=True)

    elif st.session_state["e_sub"] == "➕ 등록":
        camera_direction_controls(f"new_e_{current_year}")
        with st.form(f"new_e_{current_year}"):
            a_d = st.date_input("날짜", datetime.date.today())
            a_t = st.text_input("행사명 (필수)")
            a_c = st.text_area("내용")
            a_n = st.text_input("공지사항")
            f_col, c_col = st.columns(2, gap="small")
            a_f = f_col.file_uploader("사진/동영상 파일 (최대 15개)", accept_multiple_files=True, type=["png", "jpg", "jpeg", "webp", "mp4", "mov"], key=f"new_e_f_{current_year}")
            a_cam = c_col.camera_input("카메라로 바로 촬영", key=f"new_e_c_{current_year}")
            if st.form_submit_button("저장", type="primary"):
                if not a_t.strip():
                    st.error("행사명을 입력해주세요.")
                else:
                    with st.spinner("저장 중..."):
                        urls = [""] * 15
                        slot_idx = 0
                        if a_f:
                            for f_item in a_f:
                                if slot_idx >= 15:
                                    break
                                up_url = upload_photo(f_item, a_t)
                                if up_url:
                                    urls[slot_idx] = up_url
                                    slot_idx += 1
                        if a_cam and slot_idx < 15:
                            up_cam = upload_photo(a_cam, a_t)
                            if up_cam:
                                urls[slot_idx] = up_cam
                        act_h = [str(h).strip() for h in ws_act.row_values(1)]
                        h_map = {str(h).strip(): idx for idx, h in enumerate(act_h)}
                        new_row = [""] * len(act_h)
                        if "날짜" in h_map: new_row[h_map["날짜"]] = a_d.strftime("%Y-%m-%d")
                        if "활동명" in h_map: new_row[h_map["활동명"]] = a_t.strip()
                        if "세부내용" in h_map: new_row[h_map["세부내용"]] = a_c
                        if "공지사항" in h_map: new_row[h_map["공지사항"]] = a_n
                        if "등록일" in h_map: new_row[h_map["등록일"]] = str(datetime.datetime.now())
                        for k in range(1, 16):
                            if f"사진{k}" in h_map:
                                new_row[h_map[f"사진{k}"]] = urls[k - 1]
                        ws_act.append_row(new_row)
                    finish_and_return(f"✅ '{a_t.strip()}' 행사 등록 완료!", "e_sub", "📂 보기 및 PDF")

    elif st.session_state["e_sub"] == "📝 수정" and not df_act.empty:
        sort_act = df_act.copy()
        sort_act["sort_date"] = pd.to_datetime(sort_act["날짜"], errors="coerce")
        sort_act = sort_act.sort_values(by=["sort_date", "sheet_row"], ascending=[False, False])
        event_options = ["선택"] + sort_act["sheet_row"].tolist()
        sel_edit = st.selectbox("수정할 행사", event_options, format_func=format_event)
        if sel_edit != "선택":
            t_row_id = int(sel_edit)
            t_event = df_act[df_act["sheet_row"] == t_row_id].iloc[0]
            camera_direction_controls(f"ed_e_{current_year}_{t_row_id}")
            with st.form(f"edit_event_{current_year}_{t_row_id}"):
                e_d = st.date_input("날짜", value=parse_date_safe(t_event.get("날짜", "")))
                e_t = st.text_input("행사명", value=safe_str(t_event.get("활동명", "")))
                e_c = st.text_area("내용", value=safe_str(t_event.get("세부내용", "")))
                e_n = st.text_input("공지", value=safe_str(t_event.get("공지사항", "")))
                f_col, c_col = st.columns(2, gap="small")
                bulk_files = f_col.file_uploader("➕ 사진/영상 파일 추가", accept_multiple_files=True, type=["png", "jpg", "jpeg", "webp", "mp4", "mov"], key=f"ed_e_f_{t_row_id}")
                e_cam = c_col.camera_input("카메라로 촬영 추가", key=f"ed_e_c_{t_row_id}")
                if st.form_submit_button("📝 저장", type="primary", use_container_width=True):
                    with st.spinner("저장 중..."):
                        final_urls = [get_photo_url_safe(t_event, i) for i in range(1, 16)]
                        add_items = list(bulk_files) if bulk_files else []
                        if e_cam:
                            add_items.append(e_cam)
                        if add_items:
                            empty_slots = [idx_e for idx_e, val_u in enumerate(final_urls) if not val_u.startswith("http")]
                            for f_item, slot_i in zip(add_items, empty_slots):
                                up_u = upload_photo(f_item, e_t)
                                if up_u:
                                    final_urls[slot_i] = up_u
                        act_h = [str(h).strip() for h in ws_act.row_values(1)]
                        update_map = {"날짜": e_d.strftime("%Y-%m-%d"), "활동명": e_t, "세부내용": e_c, "공지사항": e_n}
                        for k in range(1, 16):
                            update_map[f"사진{k}"] = final_urls[k - 1]
                        cells_to_update = [gspread.Cell(t_row_id, act_h.index(k) + 1, str(v)) for k, v in update_map.items() if k in act_h]
                        if cells_to_update:
                            chunked_update(ws_act, cells_to_update)
                    finish_and_return(f"✅ '{e_t}' 행사 수정 완료!", "e_sub", "📂 보기 및 PDF")

    elif st.session_state["e_sub"] == "🚨 삭제" and not df_act.empty:
        sort_act = df_act.copy()
        sort_act["sort_date"] = pd.to_datetime(sort_act["날짜"], errors="coerce")
        sort_act = sort_act.sort_values(by=["sort_date", "sheet_row"], ascending=[False, False])
        event_options = ["선택"] + sort_act["sheet_row"].tolist()
        sel_del = st.selectbox("삭제할 행사", event_options, format_func=format_event, key="del_e")
        if st.button("🚨 삭제 실행") and sel_del != "선택":
            ws_act.delete_rows(int(sel_del))
            finish_and_return("✅ 행사 삭제 완료!", "e_sub", "📂 보기 및 PDF")

elif st.session_state["current_menu"] == "📊 통계":
    st.subheader(f"📊 {current_year}년 통계 및 누적 출석")

    m1, m2, m3, m4 = st.columns(4, gap="small")
    m1.metric("재적 학생", f"{st_count + new_count}명")
    m2.metric("선생님·교역자", f"{tc_count + ps_count}명")
    m3.metric("비활성 인원", f"{total_inact}명")
    m4.metric("활동 총합", f"{active_sum_calc}명")
    st.divider()

    st.markdown("##### 📅 주차별 출석 통계")
    if not df_stat.empty and "주차" in df_stat.columns:
        df_stat_calc = df_stat.copy()
        df_stat_calc["주차표시"] = df_stat_calc["주차"].apply(format_week_display)
        df_stat_calc["sort_date"] = df_stat_calc["주차"].apply(get_date_from_week_str)
        df_stat_calc = df_stat_calc.sort_values(by="sort_date", ascending=False).drop(columns=["sort_date"])

        rename_dict = {
            "학생재적": "유년부 재적",
            "학생출석": "유년부 출석",
            "출석": "유년부 출석",
            "새친구/추가예배": "추가",
            "총합계": "총합",
            "유년부합계": "유년부 합계",
            "추가입력(비고)": "비고",
            "내용(비고)": "행사명",
        }
        df_stat_renamed = df_stat_calc.rename(columns=rename_dict)
        df_stat_renamed.columns = [str(c).strip() for c in df_stat_renamed.columns]
        df_stat_renamed = df_stat_renamed.loc[:, ~df_stat_renamed.columns.duplicated()]

        numeric_cols = ["유년부 재적", "유년부 출석", "추가", "유년부 합계", "교사재적", "교사출석", "총합"]
        for col in numeric_cols:
            if col in df_stat_renamed.columns:
                df_stat_renamed[col] = df_stat_renamed[col].apply(parse_int_safe).astype(int)

        preferred_order = ["주차표시", "주차", "행사명", "유년부 재적", "유년부 출석", "추가", "유년부 합계", "교사재적", "교사출석", "총합", "비고", "업데이트일시"]
        actual_order = [c for c in preferred_order if c in df_stat_renamed.columns] + [c for c in df_stat_renamed.columns if c not in preferred_order]
        df_stat_display = df_stat_renamed[actual_order]

        def highlight_stat_cells(row):
            att = parse_int_safe(row.get("유년부 출석", -1))
            if att == 0:
                return ["background-color: #ffebee; color: #d32f2f; font-weight: bold;" for _ in row.index]
            styles = ["" for _ in row.index]
            for target_col in ["유년부 합계", "총합"]:
                if target_col in row.index:
                    col_idx = row.index.get_loc(target_col)
                    styles[col_idx] = "background-color: #e3f2fd; color: #0366d6; font-weight: 800;"
            return styles

        st.dataframe(df_stat_display.style.apply(highlight_stat_cells, axis=1), use_container_width=True, hide_index=True)
        st.download_button(
            "📥 주차별 통계 CSV 다운로드",
            data=df_stat_display.to_csv(index=False).encode("utf-8-sig"),
            file_name=f"{current_year}_주차별통계.csv",
            mime="text/csv",
            use_container_width=True,
        )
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
        st.markdown("<div style='background-color:#f1f8ff; padding:14px; border-radius:10px; margin-bottom:12px;'><h5 style='color:#0366d6; margin-top:0;'>🏆 학생 출석 TOP 3</h5>", unsafe_allow_html=True)
        for idx_s, sc in enumerate(top_scores):
            names_str = ", ".join(student_top[student_top["출석수"] == sc]["이름"].tolist())
            st.markdown(f"**{medals[idx_s]} {sc}회** : {names_str}")
        st.markdown("</div>", unsafe_allow_html=True)

    cumul_table = report_df[[class_col, "이름", "구분", "출석수"]].sort_values(by=["출석수", "이름"], ascending=[False, True])
    st.dataframe(cumul_table, use_container_width=True, hide_index=True)

elif st.session_state["current_menu"] == "🧾 비용집행관리" and is_admin_user:
    st.subheader(f"🧾 {current_year}년 비용집행관리")
    if not df_r.empty:
        df_r_calc = df_r.copy()
        df_r_calc["날짜_dt"] = pd.to_datetime(df_r_calc["날짜"], errors="coerce")
        df_r_calc["비용_num"] = df_r_calc["비용"].apply(parse_int_safe)
        curr_m_start = datetime.date.today().replace(day=1)
        monthly_cost = df_r_calc[df_r_calc["날짜_dt"].dt.date >= curr_m_start]["비용_num"].sum()
        total_cost = df_r_calc["비용_num"].sum()
        mc1, mc2 = st.columns(2, gap="small")
        mc1.metric(f"{curr_m_start.month}월 집행액", format_won(monthly_cost))
        mc2.metric("누적 집행액", format_won(total_cost))
        st.divider()

    r_opts = ["👀 조회", "➕ 등록", "📝 수정", "🚨 삭제"]
    r_sub_val = st.radio("메뉴", r_opts, index=r_opts.index(st.session_state["rcpt_sub"]), horizontal=True, label_visibility="collapsed", key="rcpt_sub_radio")
    if r_sub_val != st.session_state["rcpt_sub"]:
        st.session_state["rcpt_sub"] = r_sub_val
        st.rerun()

    if st.session_state["rcpt_sub"] == "👀 조회" and not df_r.empty:
        disp_r = df_r_calc[["번호", "날짜", "구매처", "내용", "비용_num", "비고"]].copy()
        disp_r["비용"] = disp_r["비용_num"].apply(format_won)
        st.dataframe(disp_r[["번호", "날짜", "구매처", "내용", "비용", "비고"]], use_container_width=True, hide_index=True)

    elif st.session_state["rcpt_sub"] == "➕ 등록":
        camera_direction_controls(f"new_rcpt_{current_year}")
        with st.form(f"new_rcpt_{current_year}"):
            rc_date = st.date_input("날짜", datetime.date.today()).strftime("%Y-%m-%d")
            rc_vendor = st.text_input("구매처")
            rc_detail = st.text_input("내용")
            rc_cost = st.number_input("비용 (원)", min_value=0, step=1000)
            rc_memo = st.text_input("비고")
            f_col, c_col = st.columns(2, gap="small")
            rc_f = f_col.file_uploader("영수증 파일/앨범", type=["png", "jpg", "jpeg", "webp"], key=f"new_rcpt_f_{current_year}")
            rc_c = c_col.camera_input("카메라로 영수증 촬영", key=f"new_rcpt_c_{current_year}")
            rc_photo = resolve_media_source(rc_f, rc_c)
            if st.form_submit_button("등록 완료", type="primary"):
                if not rc_vendor.strip() or rc_cost == 0:
                    st.error("구매처와 비용을 입력해주세요.")
                else:
                    with st.spinner("저장 중..."):
                        p_url = upload_photo(rc_photo, f"영수증_{rc_vendor}") if rc_photo else ""
                        ws_r.append_row([len(df_r) + 1 if not df_r.empty else 1, rc_date, rc_vendor, rc_detail, format_won(rc_cost), rc_memo, p_url])
                    finish_and_return(f"✅ '{rc_vendor.strip()}' 영수증 등록 완료!", "rcpt_sub", "👀 조회")

    elif st.session_state["rcpt_sub"] == "📝 수정" and not df_r.empty:
        opts = ["선택"] + df_r.apply(lambda r: f"No.{safe_str(r.get('번호', ''))} | {safe_str(r.get('구매처', ''))} | {format_won(r.get('비용', 0))}", axis=1).tolist()
        sel_idx = st.selectbox("수정 대상", range(len(opts)), format_func=lambda x: opts[x])
        if sel_idx > 0:
            target = df_r.iloc[sel_idx - 1]
            camera_direction_controls(f"ed_rcpt_{current_year}_{sel_idx}")
            with st.form(f"edit_rcpt_{current_year}"):
                e_d = st.date_input("날짜", parse_date_safe(target.get("날짜", ""))).strftime("%Y-%m-%d")
                e_v = st.text_input("구매처", value=safe_str(target.get("구매처", "")))
                e_dt = st.text_input("내용", value=safe_str(target.get("내용", "")))
                e_c = st.number_input("비용", value=parse_int_safe(target.get("비용", 0)), step=1000)
                e_m = st.text_input("비고", value=safe_str(target.get("비고", "")))
                f_col, c_col = st.columns(2, gap="small")
                e_pf = f_col.file_uploader("영수증 파일/앨범", type=["png", "jpg", "jpeg", "webp"], key=f"ed_rcpt_f_{current_year}")
                e_pc = c_col.camera_input("카메라로 촬영", key=f"ed_rcpt_c_{current_year}")
                e_p = resolve_media_source(e_pf, e_pc)
                if st.form_submit_button("수정 저장"):
                    with st.spinner("저장 중..."):
                        p_url = safe_str(target.get("영수증사진", ""))
                        if e_p:
                            up_p = upload_photo(e_p, f"영수증_{e_v}")
                            if up_p:
                                p_url = up_p
                        r_idx = int(target["sheet_row"])
                        chunked_update(ws_r, [
                            gspread.Cell(r_idx, 2, e_d),
                            gspread.Cell(r_idx, 3, e_v),
                            gspread.Cell(r_idx, 4, e_dt),
                            gspread.Cell(r_idx, 5, format_won(e_c)),
                            gspread.Cell(r_idx, 6, e_m),
                            gspread.Cell(r_idx, 7, p_url),
                        ])
                    finish_and_return("✅ 영수증 수정 완료!", "rcpt_sub", "👀 조회")

    elif st.session_state["rcpt_sub"] == "🚨 삭제" and not df_r.empty:
        opts = ["선택"] + df_r.apply(lambda r: f"No.{safe_str(r.get('번호', ''))} | {safe_str(r.get('구매처', ''))} | {format_won(r.get('비용', 0))}", axis=1).tolist()
        sel_idx = st.selectbox("삭제 대상", range(len(opts)), format_func=lambda x: opts[x], key="del_r")
        if st.button("🚨 삭제 실행") and sel_idx > 0:
            ws_r.delete_rows(int(df_r.iloc[sel_idx - 1]["sheet_row"]))
            finish_and_return("✅ 영수증 삭제 완료!", "rcpt_sub", "👀 조회")

elif st.session_state["current_menu"] == "💰 교사 회비 사용내역" and is_admin_user:
    st.subheader(f"💰 {current_year}년 교사 회비 장부")
    total_in = df_in["입금액"].apply(parse_int_safe).sum() if not df_in.empty and "입금액" in df_in.columns else 0
    total_out = df_out["지출액"].apply(parse_int_safe).sum() if not df_out.empty and "지출액" in df_out.columns else 0
    balance = total_in - total_out

    with st.container(border=True):
        col_m1, col_m2, col_m3 = st.columns(3, gap="small")
        col_m1.metric("🟢 누적 수입", format_won(total_in))
        col_m2.metric("🔴 누적 지출", format_won(total_out))
        col_m3.metric("💲 현재 잔액", format_won(balance))
    st.divider()

    l_opts = ["👀 전체 조회", "➕ 등록", "📝 수정", "🚨 삭제"]
    l_sub_val = st.radio("메뉴", l_opts, index=l_opts.index(st.session_state["dues_sub"]), horizontal=True, label_visibility="collapsed", key="dues_sub_radio")
    if l_sub_val != st.session_state["dues_sub"]:
        st.session_state["dues_sub"] = l_sub_val
        st.rerun()

    if st.session_state["dues_sub"] == "👀 전체 조회":
        col_l1, col_l2 = st.columns(2, gap="small")
        with col_l1:
            st.markdown("##### 📥 수입 내역")
            if not df_in.empty:
                disp_in = df_in[["날짜", "입금자명", "입금액", "비고"]].copy()
                disp_in["입금액"] = disp_in["입금액"].apply(format_won)
                st.dataframe(disp_in, use_container_width=True, hide_index=True)
        with col_l2:
            st.markdown("##### 📤 지출 내역")
            if not df_out.empty:
                disp_out = df_out[["날짜", "내용", "지출액", "비고"]].copy()
                disp_out["지출액"] = disp_out["지출액"].apply(format_won)
                st.dataframe(disp_out, use_container_width=True, hide_index=True)

    elif st.session_state["dues_sub"] == "➕ 등록":
        reg_opts = ["📥 입금 등록", "📤 지출 등록"]
        reg_sub_val = st.radio("등록 유형", reg_opts, index=reg_opts.index(st.session_state["dues_reg_sub"]), horizontal=True, key="dues_reg_sub_radio")
        if reg_sub_val != st.session_state["dues_reg_sub"]:
            st.session_state["dues_reg_sub"] = reg_sub_val
            st.rerun()

        if st.session_state["dues_reg_sub"] == "📥 입금 등록":
            with st.form(f"new_in_{current_year}"):
                in_date = st.date_input("입금 일자", datetime.date.today()).strftime("%Y-%m-%d")
                in_name = st.text_input("입금자명")
                in_amount = st.number_input("입금액 (원)", min_value=0, step=1000)
                in_memo = st.text_input("비고")
                if st.form_submit_button("추가", type="primary"):
                    ws_in.append_row([len(df_in) + 1 if not df_in.empty else 1, in_date, in_name, format_won(in_amount), in_memo])
                    finish_and_return("✅ 입금 내역 등록 완료!", "dues_sub", "👀 전체 조회")
        else:
            camera_direction_controls(f"new_out_{current_year}")
            with st.form(f"new_out_{current_year}"):
                out_date = st.date_input("지출 일자", datetime.date.today()).strftime("%Y-%m-%d")
                out_detail = st.text_input("내용")
                out_amount = st.number_input("지출액 (원)", min_value=0, step=1000)
                out_memo = st.text_input("비고")
                f_col, c_col = st.columns(2, gap="small")
                out_f = f_col.file_uploader("영수증 파일/앨범", type=["png", "jpg", "jpeg", "webp"], key=f"new_out_f_{current_year}")
                out_c = c_col.camera_input("카메라로 촬영", key=f"new_out_c_{current_year}")
                out_photo = resolve_media_source(out_f, out_c)
                if st.form_submit_button("추가", type="primary"):
                    with st.spinner("저장 중..."):
                        p_url = upload_photo(out_photo, f"회비지출_{out_detail}") if out_photo else ""
                        ws_out.append_row([len(df_out) + 1 if not df_out.empty else 1, out_date, out_detail, format_won(out_amount), out_memo, p_url])
                    finish_and_return("✅ 지출 내역 등록 완료!", "dues_sub", "👀 전체 조회")

    elif st.session_state["dues_sub"] == "📝 수정":
        e_type = st.radio("수정할 장부", ["입금 장부", "지출 장부"], horizontal=True)
        if e_type == "입금 장부" and not df_in.empty:
            opts = ["선택"] + df_in.apply(lambda r: f"[{safe_str(r.get('날짜', ''))} | {safe_str(r.get('입금자명', ''))} | {format_won(r.get('입금액', 0))}]", axis=1).tolist()
            idx = st.selectbox("수정 내역", range(len(opts)), format_func=lambda x: opts[x])
            if idx > 0:
                t = df_in.iloc[idx - 1]
                with st.form(f"edit_in_{current_year}"):
                    e_d = st.date_input("날짜", parse_date_safe(t.get("날짜", ""))).strftime("%Y-%m-%d")
                    e_n = st.text_input("입금자명", value=safe_str(t.get("입금자명", "")))
                    e_a = st.number_input("입금액", value=parse_int_safe(t.get("입금액", 0)), step=1000)
                    e_m = st.text_input("비고", value=safe_str(t.get("비고", "")))
                    if st.form_submit_button("저장"):
                        r_idx = int(t["sheet_row"])
                        chunked_update(ws_in, [gspread.Cell(r_idx, 2, e_d), gspread.Cell(r_idx, 3, e_n), gspread.Cell(r_idx, 4, format_won(e_a)), gspread.Cell(r_idx, 5, e_m)])
                        finish_and_return("✅ 입금 내역 수정 완료!", "dues_sub", "👀 전체 조회")
        elif e_type == "지출 장부" and not df_out.empty:
            opts = ["선택"] + df_out.apply(lambda r: f"[{safe_str(r.get('날짜', ''))} | {safe_str(r.get('내용', ''))} | {format_won(r.get('지출액', 0))}]", axis=1).tolist()
            idx = st.selectbox("수정 내역", range(len(opts)), format_func=lambda x: opts[x])
            if idx > 0:
                t = df_out.iloc[idx - 1]
                camera_direction_controls(f"ed_out_{current_year}_{idx}")
                with st.form(f"edit_out_{current_year}"):
                    e_d = st.date_input("날짜", parse_date_safe(t.get("날짜", ""))).strftime("%Y-%m-%d")
                    e_c = st.text_input("내용", value=safe_str(t.get("내용", "")))
                    e_a = st.number_input("지출액", value=parse_int_safe(t.get("지출액", 0)), step=1000)
                    e_m = st.text_input("비고", value=safe_str(t.get("비고", "")))
                    f_col, c_col = st.columns(2, gap="small")
                    e_pf = f_col.file_uploader("영수증 파일/앨범", type=["png", "jpg", "jpeg", "webp"], key=f"ed_out_f_{current_year}")
                    e_pc = c_col.camera_input("카메라로 촬영", key=f"ed_out_c_{current_year}")
                    e_p = resolve_media_source(e_pf, e_pc)
                    if st.form_submit_button("저장"):
                        with st.spinner("저장 중..."):
                            p_url = safe_str(t.get("영수증사진", ""))
                            if e_p:
                                up_p = upload_photo(e_p, f"회비지출_{e_c}")
                                if up_p:
                                    p_url = up_p
                            r_idx = int(t["sheet_row"])
                            chunked_update(ws_out, [gspread.Cell(r_idx, 2, e_d), gspread.Cell(r_idx, 3, e_c), gspread.Cell(r_idx, 4, format_won(e_a)), gspread.Cell(r_idx, 5, e_m), gspread.Cell(r_idx, 6, p_url)])
                        finish_and_return("✅ 지출 내역 수정 완료!", "dues_sub", "👀 전체 조회")

    elif st.session_state["dues_sub"] == "🚨 삭제":
        d_type = st.radio("삭제 장부", ["입금 장부", "지출 장부"], horizontal=True)
        if d_type == "입금 장부" and not df_in.empty:
            opts = ["선택"] + df_in.apply(lambda r: f"[{safe_str(r.get('날짜', ''))} | {safe_str(r.get('입금자명', ''))} | {format_won(r.get('입금액', 0))}]", axis=1).tolist()
            idx = st.selectbox("삭제 내역", range(len(opts)), format_func=lambda x: opts[x])
            if st.button("🚨 삭제") and idx > 0:
                ws_in.delete_rows(int(df_in.iloc[idx - 1]["sheet_row"]))
                finish_and_return("✅ 입금 내역 삭제 완료!", "dues_sub", "👀 전체 조회")
        elif d_type == "지출 장부" and not df_out.empty:
            opts = ["선택"] + df_out.apply(lambda r: f"[{safe_str(r.get('날짜', ''))} | {safe_str(r.get('내용', ''))} | {format_won(r.get('지출액', 0))}]", axis=1).tolist()
            idx = st.selectbox("삭제 내역", range(len(opts)), format_func=lambda x: opts[x])
            if st.button("🚨 삭제") and idx > 0:
                ws_out.delete_rows(int(df_out.iloc[idx - 1]["sheet_row"]))
                finish_and_return("✅ 지출 내역 삭제 완료!", "dues_sub", "👀 전체 조회")
