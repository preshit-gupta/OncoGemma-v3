import sqlite3
import os
import datetime

DB_FILE = "oncogemma.db"

def get_db_connection():
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db_connection()
    cursor = conn.cursor()
    
    # 1. Create cases table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS cases (
        id TEXT PRIMARY KEY,
        patient_name TEXT DEFAULT 'Unknown Patient',
        exam_type TEXT,
        patient_history TEXT,
        status TEXT DEFAULT 'Created',
        slide_name TEXT,
        slide_width INTEGER,
        slide_height INTEGER,
        report_markdown TEXT,
        created_at TEXT
    )
    """)
    
    # 2. Create patches table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS patches (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        case_id TEXT,
        filename TEXT,
        url TEXT,
        x INTEGER,
        y INTEGER,
        region INTEGER,
        tissue_percentage REAL,
        selected INTEGER DEFAULT 1,
        FOREIGN KEY (case_id) REFERENCES cases (id) ON DELETE CASCADE
    )
    """)
    
    # 3. Create findings table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS findings (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        case_id TEXT,
        patch_filename TEXT,
        mitotic_count INTEGER DEFAULT 0,
        nuclear_pleomorphism TEXT DEFAULT 'low',
        tubule_formation TEXT DEFAULT 'moderate',
        staining_intensity TEXT DEFAULT '1+',
        percentage_positive INTEGER DEFAULT 0,
        metastasis_present INTEGER DEFAULT 0,
        deposit_type TEXT DEFAULT 'none',
        extracapsular_extension INTEGER DEFAULT 0,
        is_overridden INTEGER DEFAULT 0,
        FOREIGN KEY (case_id) REFERENCES cases (id) ON DELETE CASCADE
    )
    """)
    
    conn.commit()
    conn.close()
    print("Database initialized successfully.")

# --- CASE CRUD HELPERS ---

def create_case(case_id: str, exam_type: str, patient_history: str, slide_name: str, slide_width: int = 2048, slide_height: int = 2048, patient_name: str = "Unknown Patient"):
    conn = get_db_connection()
    cursor = conn.cursor()
    created_at = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cursor.execute("""
    INSERT INTO cases (id, patient_name, exam_type, patient_history, status, slide_name, slide_width, slide_height, created_at)
    VALUES (?, ?, ?, ?, 'Created', ?, ?, ?, ?)
    """, (case_id, patient_name, exam_type, patient_history, slide_name, slide_width, slide_height, created_at))
    conn.commit()
    conn.close()

def get_case(case_id: str):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM cases WHERE id = ?", (case_id,))
    case_row = cursor.fetchone()
    conn.close()
    if case_row:
        return dict(case_row)
    return None

def get_all_cases():
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM cases ORDER BY created_at DESC")
    rows = cursor.fetchall()
    conn.close()
    return [dict(r) for r in rows]

def update_case_status(case_id: str, status: str):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("UPDATE cases SET status = ? WHERE id = ?", (status, case_id))
    conn.commit()
    conn.close()

def save_case_report(case_id: str, report_markdown: str):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("UPDATE cases SET report_markdown = ? WHERE id = ?", (report_markdown, case_id))
    conn.commit()
    conn.close()

# --- PATCH PERSISTENCE HELPERS ---

def save_extracted_patches(case_id: str, patches_list: list):
    conn = get_db_connection()
    cursor = conn.cursor()
    for p in patches_list:
        cursor.execute("""
        INSERT INTO patches (case_id, filename, url, x, y, region, tissue_percentage, selected)
        VALUES (?, ?, ?, ?, ?, ?, ?, 1)
        """, (case_id, p["filename"], p["url"], p["x"], p["y"], p["region"], p.get("tissue_percentage", 0.0)))
    conn.commit()
    conn.close()

def get_case_patches(case_id: str):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM patches WHERE case_id = ?", (case_id,))
    rows = cursor.fetchall()
    conn.close()
    return [dict(r) for r in rows]

def update_patch_selection(case_id: str, filename: str, selected: bool):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
    UPDATE patches SET selected = ? WHERE case_id = ? AND filename = ?
    """, (1 if selected else 0, case_id, filename))
    conn.commit()
    conn.close()

# --- FINDINGS HELPERS ---

def save_initial_findings(case_id: str, findings_list: list):
    conn = get_db_connection()
    cursor = conn.cursor()
    for f in findings_list:
        cursor.execute("""
        INSERT INTO findings (
            case_id, patch_filename, mitotic_count, nuclear_pleomorphism, tubule_formation,
            staining_intensity, percentage_positive, metastasis_present, deposit_type,
            extracapsular_extension, is_overridden
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
        """, (
            case_id, 
            f["patch_id"],
            f.get("mitotic_count", 0),
            f.get("nuclear_pleomorphism", "low"),
            f.get("tubule_formation", "moderate"),
            f.get("staining_intensity", "1+"),
            f.get("percentage_positive", 0),
            1 if f.get("metastasis_present", False) else 0,
            f.get("deposit_type", "none"),
            1 if f.get("extracapsular_extension", False) else 0
        ))
    conn.commit()
    conn.close()

def get_case_findings(case_id: str):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM findings WHERE case_id = ?", (case_id,))
    rows = cursor.fetchall()
    conn.close()
    res = []
    for r in rows:
        d = dict(r)
        # Convert sqlite integers back to boolean for JSON responses
        d["metastasis_present"] = bool(d["metastasis_present"])
        d["extracapsular_extension"] = bool(d["extracapsular_extension"])
        d["is_overridden"] = bool(d["is_overridden"])
        res.append(d)
    return res

def clear_findings(case_id: str):
    """Clear findings for a case (useful if re-curating patches)."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM findings WHERE case_id = ?", (case_id,))
    conn.commit()
    conn.close()

def update_finding_overrides(case_id: str, patch_filename: str, override_dict: dict):
    conn = get_db_connection()
    cursor = conn.cursor()
    
    # Build dynamic UPDATE query based on fields in override_dict
    fields = []
    values = []
    for key, val in override_dict.items():
        if key in ["mitotic_count", "nuclear_pleomorphism", "tubule_formation", 
                   "staining_intensity", "percentage_positive", "deposit_type"]:
            fields.append(f"{key} = ?")
            values.append(val)
        elif key in ["metastasis_present", "extracapsular_extension"]:
            fields.append(f"{key} = ?")
            values.append(1 if val else 0)
            
    fields.append("is_overridden = 1")
    values.append(case_id)
    values.append(patch_filename)
    
    query = f"UPDATE findings SET {', '.join(fields)} WHERE case_id = ? AND patch_filename = ?"
    cursor.execute(query, tuple(values))
    conn.commit()
    conn.close()
