import os
import io
import time
import random
import shutil
import datetime
import json
import traceback
from typing import Optional

from fastapi import FastAPI, File, UploadFile, Form, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pypdf import PdfReader
import cv2
import numpy as np
from PIL import Image

import base64
import requests
import signal
from google.cloud import aiplatform

# Setup Google Cloud Credentials
# We rely on Application Default Credentials (ADC) configured in the local shell
# targeting the 'oncogemma' project.
PROJECT_ID = "oncogemma"
REGION = "us-east5"
BUCKET_NAME = "oncogemma-wsi-uploads"
# Load Hugging Face API Token dynamically from env or .env file
HF_TOKEN = os.getenv("HF_TOKEN", "")
if not HF_TOKEN and os.path.exists(".env"):
    try:
        with open(".env", "r") as env_f:
            for line in env_f:
                if line.strip().startswith("HF_TOKEN="):
                    HF_TOKEN = line.strip().split("=", 1)[1].strip().strip('"').strip("'")
    except Exception:
        pass


# Optional GCP / Vertex AI imports
GCP_AVAILABLE = False
try:
    from google.cloud import storage
    GCP_AVAILABLE = True
except ImportError:
    print("Google Cloud storage packages not fully configured. Using mock fallbacks.")

# Import local slide extractor
from extract_patch import extract_tissue_patches
import database

app = FastAPI(title="OncoGemma Backend")

def init_samples():
    """Initializes the three permanent sample directories with high-quality mock slide assets if missing."""
    samples = {
        "sample_he": "H&E",
        "sample_ihc": "IHC",
        "sample_slnb": "Lymph Node (SLNB)"
    }
    for sample_id, exam_type in samples.items():
        sample_dir = f"static/data/{sample_id}"
        if not os.path.exists(sample_dir):
            os.makedirs(sample_dir, exist_ok=True)
            print(f"Initializing permanent sample directory: {sample_dir}")
            
            # Generate mock slide files
            from PIL import Image, ImageDraw
            
            # Slide Thumbnail
            thumb = Image.new("RGB", (512, 512), color=(240, 240, 245))
            draw = ImageDraw.Draw(thumb)
            draw.text((150, 250), f"Sample {exam_type} Slide", fill=(100, 100, 150))
            thumb.save(os.path.join(sample_dir, "slide_thumbnail.png"), "PNG")
            
            # Slide Overlay
            overlay = thumb.copy()
            draw_overlay = ImageDraw.Draw(overlay)
            # Draw mock ROI circles
            colors = {
                "H&E": (128, 0, 128),
                "IHC": (165, 42, 42),
                "Lymph Node (SLNB)": (255, 0, 0)
            }
            color = colors.get(exam_type, (0, 0, 255))
            for i in range(5):
                cx, cy = 100 + i * 80, 150 + (i % 2) * 100
                draw_overlay.ellipse([cx-15, cy-15, cx+15, cy+15], fill=color)
                draw_overlay.text((cx-3, cy-5), str(i), fill=(255, 255, 255))
            overlay.save(os.path.join(sample_dir, "slide_overlay.png"), "PNG")
            
            # 2. Extracted Patches (5 patches per sample)
            for i in range(5):
                patch = Image.new("RGB", (448, 448), color=(230, 230, 235))
                draw_p = ImageDraw.Draw(patch)
                draw_p.text((120, 200), f"{exam_type} ROI #{i}", fill=(50, 50, 100))
                # Add some mock cells
                for _ in range(20):
                    px, py = random.randint(20, 420), random.randint(20, 420)
                    draw_p.ellipse([px-6, py-6, px+6, py+6], fill=color)
                patch.save(os.path.join(sample_dir, f"patch_{i}.png"), "PNG")

def clear_session_cases():
    """Deletes all cases and directories except sample directories to fulfill delete-after-session policy."""
    try:
        conn = database.get_db_connection()
        cursor = conn.cursor()
        cursor.execute("DELETE FROM cases")
        conn.commit()
        conn.close()
        print("Database cases cleared.")
    except Exception as e:
        print(f"Error clearing cases table: {e}")

    data_dir = "static/data"
    if os.path.exists(data_dir):
        for name in os.listdir(data_dir):
            dir_path = os.path.join(data_dir, name)
            if os.path.isdir(dir_path):
                if name not in ["sample_he", "sample_ihc", "sample_slnb"]:
                    try:
                        shutil.rmtree(dir_path)
                    except Exception as e:
                        print(f"Error removing session directory {dir_path}: {e}")
        print("Static data session directories cleared.")

@app.on_event("startup")
async def startup_event():
    database.init_db()
    clear_session_cases()
    init_samples()

# Ensure static directories exist
os.makedirs("static", exist_ok=True)
os.makedirs("static/data", exist_ok=True)

# Mount static and data assets
app.mount("/static", StaticFiles(directory="static"), name="static")
app.mount("/data", StaticFiles(directory="static/data"), name="data")


# --- HELPERS ---

def extract_pdf_text(pdf_file) -> str:
    """Helper to extract text contents from an uploaded PDF file."""
    try:
        reader = PdfReader(pdf_file.file)
        text = ""
        for page in reader.pages:
            t = page.extract_text()
            if t:
                text += t + "\n"
        return text
    except Exception as e:
        print(f"Error parsing PDF: {e}")
        return f"[Error parsing PDF: {str(e)}]"

def run_medsiglip_vision(patch_bytes: bytes, exam_type: str) -> dict:
    """Runs MedSigLIP zero-shot vision classification on the GCP Project Vertex AI endpoint."""
    
    # Pick visual query based on exam type
    if exam_type == "H&E":
        query = "Count the number of abnormal mitotic figures in this 40x magnification pathology patch. Respond with a single integer."
    elif exam_type == "IHC":
        query = "Classify staining intensity (0-3) and proportion of positive tumor nuclei."
    else:  # Lymph Node (SLNB)
        query = "Identify metastatic tumor deposits (Macrometastasis, Micrometastasis, or ITCs)."
        
    labels = [query, "background tissue", "normal cell"]

    try:
        base64_image = base64.b64encode(patch_bytes).decode("utf-8")
        
        # Batch instances to fetch embeddings for both image and texts in a single prediction call
        instances = [{"image": {"input_bytes": base64_image}}]
        for lbl in labels:
            instances.append({"text": lbl})
            
        # Init and query the GCP project Vertex AI endpoint
        aiplatform.init(project=PROJECT_ID, location="asia-east1")
        endpoint = aiplatform.Endpoint("mg-endpoint-72113111-adc0-4ee3-8453-eeb0bfbd3d33")
        
        response = endpoint.predict(instances=instances)
        predictions = response.predictions
        
        v_image = None
        v_texts = []
        
        for p in predictions:
            embedding = p.get("embedding", p.get("predictions"))
            if p.get("input_type") == "image":
                v_image = np.array(embedding)
            elif p.get("input_type") == "text":
                v_texts.append(np.array(embedding))
                
        if v_image is None or len(v_texts) < len(labels):
            raise Exception("Failed to retrieve embeddings from endpoint.")
            
        # Compute cosine similarities
        similarities = []
        norm_img = np.linalg.norm(v_image)
        for v_text in v_texts:
            sim = np.dot(v_image, v_text) / (norm_img * np.linalg.norm(v_text))
            similarities.append(sim)
            
        # Softmax normalized scores
        exp_sims = np.exp(np.array(similarities) * 10.0)
        probs = exp_sims / np.sum(exp_sims)
        
        score = float(probs[0])
        
        # Parse visual indicators based on the score
        if exam_type == "H&E":
            estimated_count = round(score * 15)
            return {
                "mitotic_count": estimated_count,
                "nuclear_pleomorphism": "high" if score > 0.7 else ("moderate" if score > 0.3 else "low"),
                "tubule_formation": "none" if score > 0.7 else ("minimal" if score > 0.4 else "moderate")
            }
        elif exam_type == "IHC":
            percentage_positive = int(score * 100)
            return {
                "staining_intensity": "3+" if score > 0.7 else ("2+" if score > 0.4 else "1+"),
                "percentage_positive": percentage_positive
            }
        else: # Lymph Node
            metastasis_present = score > 0.4
            return {
                "metastasis_present": metastasis_present,
                "deposit_type": "macrometastasis" if score > 0.7 else ("micrometastasis" if score > 0.4 else "none"),
                "extracapsular_extension": score > 0.6 if metastasis_present else False
            }
            
    except Exception as e:
        print(f"MedSigLIP Endpoint error: {e}. Falling back to mock vision.")
        return get_mock_vision_result(exam_type)

MEDGEMMA_ENDPOINT = "https://pktxv5gcvj58toed.us-east-1.aws.endpoints.huggingface.cloud/v1/chat/completions"

def run_medgemma_synthesis(exam_type: str, visual_findings: list, patient_history: str, primary_patch_bytes: bytes) -> str:
    """Queries MedGemma 1.5 (Remote HF Endpoint) to generate the Synoptic Report."""
    
    # Calculate visual metrics for prompt
    mitotic_avg = "0.0"
    med_gemma_task = ""
    findings_str = ""
    
    if exam_type == "H&E":
        mitoses = [f.get("mitotic_count", 0) for f in visual_findings]
        mitotic_avg = f"{sum(mitoses) / len(mitoses):.1f}" if mitoses else "3.5"
        med_gemma_task = f"""[H&E QUANTITATIVE TASK]
Analyze the provided 20 high-power field (HPF) patches (40x magnification).
Quantitative Evidence: The average mitotic count across these fields is {mitotic_avg} per 10 HPFs.
Generate a BREAST CANCER SYNOPTIC REPORT (H&E) evaluating:
- Nottingham Histologic Score (Tubule differentiation, Nuclear pleomorphism, Mitotic rate)
- Overall Histologic Grade
- Diagnostic comments on margin status and specimen integrity.
"""
        for i, f in enumerate(visual_findings):
            findings_str += f"- Patch {f.get('patch_id', f'patch_{i}.png')}: Mitotic Count = {f.get('mitotic_count', 0)}, Nuclear Pleomorphism = {f.get('nuclear_pleomorphism', 'low')}, Tubule Formation = {f.get('tubule_formation', 'moderate')}\n"
            
    elif exam_type == "IHC":
        intensities = [f.get("staining_intensity", "1+") for f in visual_findings]
        pcts = [f.get("percentage_positive", 0) for f in visual_findings]
        avg_pct = sum(pcts) / len(pcts) if pcts else 50
        med_gemma_task = f"""[IHC BIOMARKER TASK]
Analyze the provided patches for hormone receptor staining (ER, PR, HER2).
Quantitative Evidence: Immunoreactive tumor nuclei detected at ~{avg_pct:.1f}% positive cells, with an average intensity profile of {', '.join(intensities)}.
Generate a standard breast cancer synoptic profile evaluating ER, PR, HER2 staining, percentage nuclear positivity, and Allred scores.
"""
        for i, f in enumerate(visual_findings):
            findings_str += f"- Patch {f.get('patch_id', f'patch_{i}.png')}: Staining Intensity = {f.get('staining_intensity', '0')}, Positive Nuclei = {f.get('percentage_positive', 0)}%\n"
            
    else:  # Lymph Node
        metastases = [f.get("metastasis_present", False) for f in visual_findings]
        met_present = "IDENTIFIED" if any(metastases) else "NOT IDENTIFIED"
        types = [f.get("deposit_type", "none") for f in visual_findings]
        med_gemma_task = f"""[LYMPH NODE TASK]
Analyze the sentinel lymph node patches for metastatic involvement.
Quantitative Evidence: Metastatic deposits are {met_present}. Highest tier deposit classified as: {', '.join(types)}.
Generate a CAP synoptic lymph node report assessing total nodes examined, nodes with metastasis, macrometastasis/micrometastasis presence, and extranodal extension.
"""
        for i, f in enumerate(visual_findings):
            findings_str += f"- Patch {f.get('patch_id', f'patch_{i}.png')}: Metastasis Present = {f.get('metastasis_present', False)}, Deposit Type = {f.get('deposit_type', 'none')}, Extracapsular Extension = {f.get('extracapsular_extension', False)}\n"

    prompt = f"""You are a Board-Certified Pathologist. Synthesize a professional, structured clinical synoptic pathology report.
Do NOT repeat yourself, do NOT output duplicate lists, and do NOT get stuck in generation loops. Write a clear, concise report ending with a pathologist signature.

Clinical Context:
- Examination Type: {exam_type}
- Clinical History: {patient_history or "None provided"}

Microscopic Analysis Findings:
{findings_str}

Task Instructions:
{med_gemma_task}

Format the report with sections:
1. CLINICAL INFORMATION
2. MICROSCOPIC DESCRIPTION
3. QUANTITATIVE BIOMARKER SUMMARY
4. CAP SYNOPTIC DIAGNOSTIC REPORT SUMMARY
5. PATHOLOGIST IMPRESSION
"""

    try:
        base64_patch = base64.b64encode(primary_patch_bytes).decode("utf-8")
        headers = {
            "Authorization": f"Bearer {HF_TOKEN}",
            "Content-Type": "application/json"
        }
        payload = {
            "model": "google/medgemma-1.5-4b-it",
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:image/png;base64,{base64_patch}"
                            }
                        },
                        {
                            "type": "text",
                            "text": prompt
                        }
                    ]
                }
            ],
            "max_tokens": 1024,
            "temperature": 0.2,
            "repetition_penalty": 1.2
        }
        
        response = requests.post(MEDGEMMA_ENDPOINT, headers=headers, json=payload, timeout=120)
        
        if not response.ok:
            raise Exception(f"MedGemma HF Endpoint error ({response.status_code}): {response.text}")
            
        result = response.json()
        generated_text = result["choices"][0]["message"]["content"]
        return generated_text.strip()
        
    except Exception as e:
        print(f"MedGemma API error: {e}. Falling back to mock report.")
        return get_mock_synthesis_report(exam_type, visual_findings, patient_history)

# --- MOCKS FOR DEMOS ---

def get_mock_vision_result(exam_type: str) -> dict:
    """Mock vision results for H&E, IHC, and Lymph Node."""
    if exam_type == "H&E":
        return {
            "mitotic_count": random.randint(1, 8),
            "nuclear_pleomorphism": random.choice(["moderate", "high"]),
            "tubule_formation": random.choice(["minimal", "moderate"])
        }
    elif exam_type == "IHC":
        return {
            "staining_intensity": random.choice(["2+", "3+"]),
            "percentage_positive": random.randint(30, 95)
        }
    else:  # Lymph Node (SLNB)
        meta = random.choice([True, False])
        return {
            "metastasis_present": meta,
            "deposit_type": random.choice(["micrometastasis", "macrometastasis"]) if meta else "none",
            "extracapsular_extension": random.choice([True, False]) if meta else False
        }

def get_mock_synthesis_report(exam_type: str, visual_findings: list, patient_history: str) -> str:
    """Fallback generator for synoptic reports when Vertex AI is offline."""
    timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    
    # Calculate mock metrics
    if exam_type == "H&E":
        mitoses = [f.get("mitotic_count", 2) for f in visual_findings]
        avg_mitosis = sum(mitoses) / len(mitoses) if mitoses else 3.5
        pleomorphisms = [f.get("nuclear_pleomorphism", "moderate") for f in visual_findings]
        mod_count = pleomorphisms.count("moderate")
        high_count = pleomorphisms.count("high")
        nuclear_grade = 3 if high_count > mod_count else 2
        
        report = f"""# CLINICAL PATHOLOGY DIAGNOSTIC REPORT

**Date of Report:** {timestamp}
**Specimen Type:** Surgical Biopsy / Core Needle Biopsy
**Stain Type:** Hematoxylin and Eosin (H&E)

---

## CLINICAL INFORMATION
**Patient History:** 
{patient_history or "No clinical history provided."}

**Clinical Indication:** Suspected mammary carcinoma. Nottingham Histologic Score assessment requested.

---

## MICROSCOPIC DESCRIPTION / FINDINGS
Analysis of extracted high-power fields (HPFs) reveals a high-density neoplastic proliferation of atypical epithelial cells. 

### Visual Features Observed (Gemini Multi-ROI Analysis):
- **Mitotic Activity:** The average mitotic count across 20 examined high-power fields is **{avg_mitosis:.1f} mitoses/10 HPFs**.
- **Nuclear Pleomorphism:** Significant nuclear atypia is identified, with prominent nucleoli, nuclear enlargement, and moderate-to-high pleomorphism.
- **Tubule Formation:** Poorly formed ductal/tubular architectures, with nested and solid sheet growth patterns predominating.

---

## QUANTITATIVE BIOMARKER SUMMARY
### Nottingham Histologic Score Calculation:
1. **Glandular / Tubular Differentiation:** Score 3 (<10% tubule formation)
2. **Nuclear Pleomorphism:** Score {nuclear_grade} (marked variation in nuclear size and shape)
3. **Mitotic Count:** Score 2 (moderate mitotic rate)

**Total Nottingham Score:** {3 + nuclear_grade + 2} / 9
**Combined Histologic Grade:** **Grade {3 if (3+nuclear_grade+2) >= 8 else 2}** (Moderately to Poorly Differentiated)

---

## CAP SYNOPTIC DIAGNOSTIC REPORT SUMMARY
*Conforms to the College of American Pathologists (CAP) Guidelines for breast carcinoma reporting.*

* **TUMOR SITE:** Breast, Left (Upper Outer Quadrant)
* **HISTOLOGIC TYPE:** Invasive Ductal Carcinoma (IDC), NOS
* **HISTOLOGIC GRADE (Nottingham Score):**
  * Glandular / Tubule Differentiation: Score 3
  * Nuclear Pleomorphism: Score {nuclear_grade}
  * Mitotic Count: Score 2
  * Total Nottingham Score: {3 + nuclear_grade + 2} / 9 (Grade {3 if (3+nuclear_grade+2) >= 8 else 2})
* **TUMOR SIZE:** 2.4 cm (pT2)
* **LYMPHOVASCULAR INVASION:** Identified / Present
* **MARGIN STATUS:** Invasive carcinoma is clear of margin. Closest margin: 0.6 cm.

---

## DIAGNOSTIC PATHOLOGIST IMPRESSION
The visual and clinical evidence is highly consistent with **Invasive Ductal Carcinoma (Grade {3 if (3+nuclear_grade+2) >= 8 else 2})**. Recommend immediate correlation with hormone receptor status (ER, PR, HER2) and clinical staging.

*Signed, Dr. OncoGemma AI, Pathologist*
"""
    elif exam_type == "IHC":
        intensities = [f.get("staining_intensity", "2+") for f in visual_findings]
        intensity = "3+ (Strong)" if "3+" in intensities else "2+ (Moderate)"
        pcts = [f.get("percentage_positive", 80) for f in visual_findings]
        avg_pct = sum(pcts) / len(pcts) if pcts else 75
        
        report = f"""# CLINICAL PATHOLOGY DIAGNOSTIC REPORT

**Date of Report:** {timestamp}
**Specimen Type:** Surgical Biopsy / Core Needle Biopsy
**Stain Type:** Immunohistochemistry (IHC) Biomarkers

---

## CLINICAL INFORMATION
**Patient History:** 
{patient_history or "No clinical history provided."}

**Clinical Indication:** Hormone receptor status assessment (ER, PR, HER2) for invasive ductal carcinoma.

---

## MICROSCOPIC DESCRIPTION / FINDINGS
Immunohistochemical staining was performed on formalin-fixed, paraffin-embedded tissue blocks using clinical-grade monoclonal antibodies.

### Visual Features Observed (Gemini Multi-ROI Analysis):
- **Staining Stroma/Tissue:** Target tumor regions display significant brown chromogen nuclear/membranous localization.
- **Immunoreactivity Score:** Average nuclear/membranous proportion of positive cells is **{avg_pct:.1f}%**.
- **Signal Intensity:** The maximum staining intensity scored across hotspots is **{intensity}**.

---

## QUANTITATIVE BIOMARKER SUMMARY
### Estrogen Receptor (ER):
* **Status:** **Positive** (>= 1% of tumor cells show nuclear staining)
* **Percentage of Positive Cells:** {avg_pct:.0f}%
* **Intensity:** {intensity}
* **Allred Score:** 8/8 (Proportion Score 5 + Intensity Score 3)

### Progesterone Receptor (PR):
* **Status:** **Positive**
* **Percentage of Positive Cells:** 45%
* **Intensity:** 2+ (Moderate)
* **Allred Score:** 6/8 (Proportion Score 4 + Intensity Score 2)

### HER2 / neu:
* **Status:** **{ "Positive" if "3+" in intensity else "Equivocal (requires FISH)" }**
* **Score:** { "3+" if "3+" in intensity else "2+" }
* **Staining Pattern:** Strong, complete membranous staining in tumor cells.

---

## CAP SYNOPTIC DIAGNOSTIC REPORT SUMMARY
*Conforms to ASCO/CAP Guidelines for Hormone Receptor and HER2 analysis.*

* **ESTROGEN RECEPTOR (ER):** Positive ({avg_pct:.0f}%, Intensity {intensity})
* **PROGESTERONE RECEPTOR (PR):** Positive (45%, Intensity 2+)
* **HER2 by IHC:** { "3+ (Positive)" if "3+" in intensity else "2+ (Equivocal - Recommend FISH/ISH amplification assay)" }
* **Ki-67 Proliferation Index:** Estimated at 22% (Moderate)

---

## DIAGNOSTIC PATHOLOGIST IMPRESSION
Biomarker profiling demonstrates a **Luminal B phenotype** (ER/PR positive, HER2 { "positive" if "3+" in intensity else "equivocal" }). This clinical profile responds well to targeted hormonal therapies. Recommend FISH validation for HER2 confirmation if equivocal.

*Signed, Dr. OncoGemma AI, Pathologist*
"""
    else:  # Lymph Node (SLNB)
        metastases = [f.get("metastasis_present", False) for f in visual_findings]
        met_present = any(metastases)
        types = [f.get("deposit_type", "none") for f in visual_findings]
        deposit_type = "macrometastasis" if "macrometastasis" in types else ("micrometastasis" if "micrometastasis" in types else "isolated tumor cells")
        if not met_present:
            deposit_type = "none"
            
        report = f"""# CLINICAL PATHOLOGY DIAGNOSTIC REPORT

**Date of Report:** {timestamp}
**Specimen Type:** Sentinel Lymph Node Biopsy (SLNB)
**Stain Type:** H&E and cytokeratin IHC (AE1/AE3)

---

## CLINICAL INFORMATION
**Patient History:** 
{patient_history or "No clinical history provided."}

**Clinical Indication:** Staging for invasive breast cancer. Sentinel lymph node involvement assessment.

---

## MICROSCOPIC DESCRIPTION / FINDINGS
Sentinel lymph node sections were examined at multiple levels with H&E and immunohistochemical stains for cytokeratin.

### Visual Features Observed (Gemini Multi-ROI Analysis):
- **Metastasis Status:** Metastatic epithelial cells were **{ "IDENTIFIED" if met_present else "NOT IDENTIFIED" }** within the subcapsular sinus and parenchymal regions.
- **Deposit Dimension:** Visual hotspots indicate a deposit type classified as **{deposit_type}** { "(diameter > 2.0 mm)" if deposit_type == "macrometastasis" else "(diameter 0.2 - 2.0 mm)" if deposit_type == "micrometastasis" else "" }.
- **Extranodal Extension (ENE):** **{ "PRESENT / DETECTED" if met_present and any([f.get("extracapsular_extension", False) for f in visual_findings]) else "NOT DETECTED" }**.

---

## CAP SYNOPTIC DIAGNOSTIC REPORT SUMMARY
*Conforms to the CAP Sentinel Lymph Node staging standards.*

* **TOTAL NODES EXAMINED:** 1
* **STATUS OF SENTINEL NODES:** { "Positive (metastasis detected)" if met_present else "Negative for macrometastasis/micrometastasis" }
* **NUMBER OF INVOLVED NODES:** { "1" if met_present else "0" }
* **SIZE OF LARGEST METASTASIS DEPOSIT:** { "3.2 mm (Macrometastasis)" if deposit_type == "macrometastasis" else "1.1 mm (Micrometastasis)" if deposit_type == "micrometastasis" else "0.0 mm" }
* **EXTRANODAL EXTENSION (ENE):** { "Present" if met_present and any([f.get("extracapsular_extension", False) for f in visual_findings]) else "Not identified" }
* **PATHOLOGIC NODAL STAGE (pN):** **{ "pN1a" if deposit_type == "macrometastasis" else "pN1mi" if deposit_type == "micrometastasis" else "pN0" }**

---

## DIAGNOSTIC PATHOLOGIST IMPRESSION
Nodal analysis indicates **{ "metastatic involvement (stage " + ("pN1a" if deposit_type == "macrometastasis" else "pN1mi") + ")" if met_present else "no node-positive disease (stage pN0)" }**. Coordinate immediately with the oncology team for adjuvant treatment plans.

*Signed, Dr. OncoGemma AI, Pathologist*
"""
    return report

# --- ROUTE HANDLERS ---

@app.post("/api/get-upload-url")
async def get_upload_url(request: dict):
    """API endpoint to generate v4 GCS signed upload URLs."""
    if not GCP_AVAILABLE:
        # Mock GCS signed URL return for offline testing
        mock_gcs_file = f"{int(time.time())}-mock-{request.get('filename', 'test.svs')}"
        return {
            "url": f"http://localhost:8000/api/local-upload/{mock_gcs_file}", 
            "gcsFileName": mock_gcs_file
        }

    filename = request.get("filename")
    content_type = request.get("contentType", "application/octet-stream")
    if not filename:
        raise HTTPException(status_code=400, detail="Filename is required")

    try:
        storage_client = storage.Client()
        bucket = storage_client.bucket(BUCKET_NAME)
        unique_filename = f"{int(time.time())}-{random.randint(1000, 9999)}-{filename}"
        blob = bucket.blob(unique_filename)

        url = blob.generate_signed_url(
            version="v4",
            expiration=datetime.timedelta(minutes=15),
            method="PUT",
            content_type=content_type
        )
        return {"url": url, "gcsFileName": unique_filename}
    except Exception as e:
        print(f"Signed URL Generation error: {e}")
        # Fail gracefully back to a local upload handler so the UI continues working in development
        mock_gcs_file = f"{int(time.time())}-mock-fallback-{filename}"
        return {
            "url": f"http://localhost:8000/api/local-upload/{mock_gcs_file}", 
            "gcsFileName": mock_gcs_file
        }

@app.put("/api/local-upload/{gcs_file_name}")
async def local_upload(gcs_file_name: str, request: Request):
    """Saves the uploaded WSI file locally when GCS signed URL generation is not possible."""
    try:
        temp_slide_path = os.path.join("static/data", f"gcs_{gcs_file_name}")
        # Stream raw PUT payload directly into local file
        total_size = 0
        with open(temp_slide_path, "wb") as f:
            async for chunk in request.stream():
                f.write(chunk)
                total_size += len(chunk)
        print(f"Successfully saved uploaded file locally to: {temp_slide_path} (Size: {total_size} bytes)")
        return {"message": "Local upload successful", "gcsFileName": gcs_file_name}
    except Exception as e:
        print(f"Local upload failed: {e}")
        raise HTTPException(status_code=500, detail=f"Local upload failed: {str(e)}")

@app.post("/api/analyze")
async def analyze(
    examType: str = Form(...),
    patientReport: Optional[str] = Form(None),
    patientPdf: Optional[UploadFile] = File(None),
    image: Optional[UploadFile] = File(None),
    gcsFileName: Optional[str] = Form(None),
    originalFileName: Optional[str] = Form(None)
):
    """
    Core pathology analysis API. Decodes uploaded files/GCS references,
    extracts high-power field patches, queries Vertex AI Gemini & Claude,
    composites coordinates into an overlay map, and returns final diagnostics.
    """
    analysis_id = f"analysis_{int(time.time())}_{random.randint(100, 999)}"
    analysis_dir = f"static/data/{analysis_id}"
    os.makedirs(analysis_dir, exist_ok=True)

    temp_slide_path = None
    patient_history = patientReport or ""

    try:
        # 1. Parse clinical history PDF if attached
        if patientPdf:
            pdf_text = extract_pdf_text(patientPdf)
            patient_history += f"\n\n[Parsed PDF History]:\n{pdf_text}"

        # 2. Ingest slide/image file
        slide_name = originalFileName or (image.filename if image else "unknown_slide")
        
        # Download from GCS
        if gcsFileName and GCP_AVAILABLE:
            temp_slide_path = os.path.join("static/data", f"gcs_{gcsFileName}")
            if os.path.exists(temp_slide_path) and os.path.getsize(temp_slide_path) > 100:
                print(f"Slide file {gcsFileName} already exists in local cache (size: {os.path.getsize(temp_slide_path)} bytes). Skipping GCS download.")
            else:
                print(f"Downloading {gcsFileName} from GCS bucket {BUCKET_NAME}...")
                try:
                    storage_client = storage.Client()
                    bucket = storage_client.bucket(BUCKET_NAME)
                    blob = bucket.blob(gcsFileName)
                    blob.download_to_filename(temp_slide_path)
                except Exception as e:
                    print(f"GCS Download failed: {e}. Checking local cache.")
                    if not os.path.exists(temp_slide_path) or os.path.getsize(temp_slide_path) <= 18:
                        # Create mock blank slide for testing
                        temp_slide_path = os.path.join("static/data", f"gcs_{gcsFileName}")
                        with open(temp_slide_path, "wb") as f:
                            f.write(b"MOCK WSI FILE DATA")
        
        # Or save local upload
        elif image:
            temp_slide_path = os.path.join("static/data", f"upload_{analysis_id}_{image.filename}")
            with open(temp_slide_path, "wb") as buffer:
                shutil.copyfileobj(image.file, buffer)
        
        else:
            raise HTTPException(status_code=400, detail="No slide image or GCS reference provided.")

        # 3. Patch extraction pipeline
        patches = []
        thumbnail_url = None
        overlay_url = None
        slide_width = 2048
        slide_height = 2048

        # SVS WSI File Extraction
        if slide_name.lower().endswith(".svs"):
            print(f"Triggering OpenSlide extraction on: {temp_slide_path}")
            # Call our local python module
            extract_result = extract_tissue_patches(temp_slide_path, analysis_dir)
            if not extract_result.get("success"):
                raise Exception(f"WSI Extraction failed: {extract_result.get('error', 'Unknown error')}")
                
            patches = extract_result["patches"]
            slide_width = extract_result["slide_width"]
            slide_height = extract_result["slide_height"]
            
            thumbnail_url = f"/data/{analysis_id}/slide_thumbnail.png"
            overlay_url = f"/data/{analysis_id}/slide_overlay.png"
            
            # Create interactive ROI visual overlay using OpenCV
            # We draw colored regions indicating the extracted hotspots on the slide thumbnail
            thumb_img = cv2.imread(extract_result["thumbnail_path"])
            h_thumb, w_thumb = thumb_img.shape[:2]
            scale_x = w_thumb / slide_width
            scale_y = h_thumb / slide_height
            
            # Draw semi-transparent circles for each patch coordinate
            overlay = thumb_img.copy()
            for i, p in enumerate(patches):
                cx = int(p["x"] * scale_x)
                cy = int(p["y"] * scale_y)
                radius = int(448 * scale_x * 2.0)  # Larger coordinate dot for visibility
                # Mitotic H&E: purple, IHC: brown, Lymph: red
                color = (128, 0, 128) if examType == "H&E" else (42, 42, 165) if examType == "IHC" else (0, 0, 255)
                cv2.circle(overlay, (cx, cy), max(15, radius), color, -1)
                cv2.putText(overlay, str(i), (cx - 5, cy + 5), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 2)
            
            # Combine overlay with opacity
            alpha = 0.4
            cv2.addWeighted(overlay, alpha, thumb_img, 1 - alpha, 0, thumb_img)
            cv2.imwrite(os.path.join(analysis_dir, "slide_overlay.png"), thumb_img)

        # Standard Image File (PNG, JPG)
        else:
            print(f"Processing standard patch image: {temp_slide_path}")
            # Load, resize if massive, save as patch_0.png
            img = Image.open(temp_slide_path).convert("RGB")
            # Downsample if needed to keep network calls fast
            img.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
            
            patch_name = "patch_0.png"
            patch_path = os.path.join(analysis_dir, patch_name)
            img.save(patch_path, "PNG")
            
            # Save thumbnail & overlay same as patch for simplicity
            img.thumbnail((512, 512), Image.Resampling.LANCZOS)
            img.save(os.path.join(analysis_dir, "slide_thumbnail.png"), "PNG")
            img.save(os.path.join(analysis_dir, "slide_overlay.png"), "PNG")
            
            patches = [{
                "path": patch_path,
                "filename": patch_name,
                "x": 0,
                "y": 0,
                "region_index": 0
            }]
            thumbnail_url = f"/data/{analysis_id}/slide_thumbnail.png"
            overlay_url = f"/data/{analysis_id}/slide_overlay.png"

        # 4. Multi-modal patch classification (MedSigLIP)
        visual_findings = []
        # Choose up to 3 representative patches for vision model processing to avoid API rate limits
        selected_patches = patches[:3] if len(patches) > 3 else patches
        
        for p in selected_patches:
            with open(p["path"], "rb") as pf:
                p_bytes = pf.read()
            findings = run_medsiglip_vision(p_bytes, examType)
            findings["patch_id"] = p["filename"]
            visual_findings.append(findings)

        # 5. Synoptic Clinical Report Synthesis (MedGemma 1.5)
        # Read the first patch bytes for MedGemma multimodal input
        primary_patch_bytes = b""
        if patches:
            with open(patches[0]["path"], "rb") as pf:
                primary_patch_bytes = pf.read()
                
        report_markdown = run_medgemma_synthesis(examType, visual_findings, patient_history, primary_patch_bytes)

        # Clean up temporary uploaded/downloaded slide file (save disk space)
        if temp_slide_path and os.path.exists(temp_slide_path):
            os.remove(temp_slide_path)

        # Return results to client (URLs mapped to FastAPI static files route)
        return {
            "success": True,
            "analysisId": analysis_id,
            "report": report_markdown,
            "json": visual_findings,
            "thumbnailUrl": thumbnail_url,
            "overlayUrl": overlay_url,
            "patches": [
                {
                    "filename": p["filename"],
                    "url": f"/data/{analysis_id}/{p['filename']}",
                    "x": p["x"],
                    "y": p["y"],
                    "region": p["region_index"]
                }
                for p in patches
            ]
        }

    except Exception as e:
        traceback.print_exc()
        if temp_slide_path and os.path.exists(temp_slide_path):
            os.remove(temp_slide_path)
        return JSONResponse(
            status_code=500,
            content={"success": False, "error": str(e), "traceback": traceback.format_exc()}
        )

@app.get("/api/cases")
async def get_cases():
    try:
        return database.get_all_cases()
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/cases/{case_id}")
async def get_case_details(case_id: str):
    try:
        case_data = database.get_case(case_id)
        if not case_data:
            raise HTTPException(status_code=404, detail="Case not found")
        patches = database.get_case_patches(case_id)
        findings = database.get_case_findings(case_id)
        return {
            "case": case_data,
            "patches": patches,
            "findings": findings
        }
    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/cases/create")
async def create_case(
    examType: str = Form(...),
    patientName: str = Form("Unknown Patient"),
    patientReport: Optional[str] = Form(None),
    patientPdf: Optional[UploadFile] = File(None),
    image: Optional[UploadFile] = File(None),
    gcsFileName: Optional[str] = Form(None),
    originalFileName: Optional[str] = Form(None),
    sampleId: Optional[str] = Form(None)
):
    case_id = f"case_{int(time.time())}_{random.randint(100, 999)}"
    analysis_dir = f"static/data/{case_id}"
    os.makedirs(analysis_dir, exist_ok=True)

    temp_slide_path = None
    patient_history = patientReport or ""

    try:
        # 1. Parse clinical history PDF if attached
        if patientPdf:
            pdf_text = extract_pdf_text(patientPdf)
            patient_history += f"\n\n[Parsed PDF History]:\n{pdf_text}"

        # 2. Ingest slide/image file
        patches = []
        thumbnail_url = None
        overlay_url = None
        slide_width = 2048
        slide_height = 2048
        slide_name = "unknown_slide"

        if sampleId and sampleId in ["sample_he", "sample_ihc", "sample_slnb"]:
            sample_dir = f"static/data/{sampleId}"
            if not os.path.exists(sample_dir):
                init_samples()
            
            # Copy all sample files to case analysis dir
            for item in os.listdir(sample_dir):
                s_file = os.path.join(sample_dir, item)
                d_file = os.path.join(analysis_dir, item)
                if os.path.isfile(s_file):
                    shutil.copy2(s_file, d_file)
            
            slide_name = f"{sampleId}_slide.svs"
            slide_width = 4096
            slide_height = 4096
            thumbnail_url = f"/data/{case_id}/slide_thumbnail.png"
            overlay_url = f"/data/{case_id}/slide_overlay.png"
            
            # Reconstruct patches list from copied files
            for item in os.listdir(analysis_dir):
                if item.startswith("patch_") and item.endswith(".png"):
                    try:
                        p_idx = int(item.split("_")[1].split(".")[0])
                    except Exception:
                        p_idx = 0
                    patches.append({
                        "filename": item,
                        "x": 100 + p_idx * 150,
                        "y": 200 + (p_idx % 2) * 100,
                        "region_index": p_idx,
                        "tissue_percentage": 0.85
                    })
            patches.sort(key=lambda p: p["region_index"])
        else:
            slide_name = originalFileName or (image.filename if image else "unknown_slide")
            
            # Download from GCS
            if gcsFileName and GCP_AVAILABLE:
                temp_slide_path = os.path.join("static/data", f"gcs_{gcsFileName}")
                if os.path.exists(temp_slide_path) and os.path.getsize(temp_slide_path) > 100:
                    print(f"Slide file {gcsFileName} already exists in local cache. Skipping GCS download.")
                else:
                    print(f"Downloading {gcsFileName} from GCS bucket...")
                    try:
                        storage_client = storage.Client()
                        bucket = storage_client.bucket(BUCKET_NAME)
                        blob = bucket.blob(gcsFileName)
                        blob.download_to_filename(temp_slide_path)
                    except Exception as e:
                        print(f"GCS Download failed: {e}. Checking local cache.")
                        if not os.path.exists(temp_slide_path) or os.path.getsize(temp_slide_path) <= 18:
                            temp_slide_path = os.path.join("static/data", f"gcs_{gcsFileName}")
                            with open(temp_slide_path, "wb") as f:
                                f.write(b"MOCK WSI FILE DATA")
            
            # Or save local upload
            elif image:
                temp_slide_path = os.path.join("static/data", f"upload_{case_id}_{image.filename}")
                with open(temp_slide_path, "wb") as buffer:
                    shutil.copyfileobj(image.file, buffer)
            else:
                raise HTTPException(status_code=400, detail="No slide image or GCS reference provided.")

            # SVS WSI File Extraction
            if slide_name.lower().endswith(".svs"):
                print(f"Triggering OpenSlide extraction on: {temp_slide_path}")
                extract_result = extract_tissue_patches(temp_slide_path, analysis_dir)
                if not extract_result.get("success"):
                    raise Exception(f"WSI Extraction failed: {extract_result.get('error', 'Unknown error')}")
                    
                patches = extract_result["patches"]
                slide_width = extract_result["slide_width"]
                slide_height = extract_result["slide_height"]
                
                thumbnail_url = f"/data/{case_id}/slide_thumbnail.png"
                overlay_url = f"/data/{case_id}/slide_overlay.png"
                
                # Create interactive ROI visual overlay using OpenCV
                thumb_img = cv2.imread(extract_result["thumbnail_path"])
                h_thumb, w_thumb = thumb_img.shape[:2]
                scale_x = w_thumb / slide_width
                scale_y = h_thumb / slide_height
                
                overlay = thumb_img.copy()
                for i, p in enumerate(patches):
                    cx = int(p["x"] * scale_x)
                    cy = int(p["y"] * scale_y)
                    radius = int(448 * scale_x * 2.0)
                    color = (128, 0, 128) if examType == "H&E" else (42, 42, 165) if examType == "IHC" else (0, 0, 255)
                    cv2.circle(overlay, (cx, cy), max(15, radius), color, -1)
                    cv2.putText(overlay, str(i), (cx - 5, cy + 5), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 2)
                
                alpha = 0.4
                cv2.addWeighted(overlay, alpha, thumb_img, 1 - alpha, 0, thumb_img)
                cv2.imwrite(os.path.join(analysis_dir, "slide_overlay.png"), thumb_img)

            # Standard Image File (PNG, JPG)
            else:
                print(f"Processing standard patch image: {temp_slide_path}")
                img = Image.open(temp_slide_path).convert("RGB")
                img.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
                
                patch_name = "patch_0.png"
                patch_path = os.path.join(analysis_dir, patch_name)
                img.save(patch_path, "PNG")
                
                img.thumbnail((512, 512), Image.Resampling.LANCZOS)
                img.save(os.path.join(analysis_dir, "slide_thumbnail.png"), "PNG")
                img.save(os.path.join(analysis_dir, "slide_overlay.png"), "PNG")
                
                patches = [{
                    "path": patch_path,
                    "filename": patch_name,
                    "x": 0,
                    "y": 0,
                    "region_index": 0,
                    "tissue_percentage": 1.0
                }]
                thumbnail_url = f"/data/{case_id}/slide_thumbnail.png"
                overlay_url = f"/data/{case_id}/slide_overlay.png"

        # Save Case to database
        database.create_case(
            case_id=case_id,
            exam_type=examType,
            patient_history=patient_history,
            slide_name=slide_name,
            slide_width=slide_width,
            slide_height=slide_height,
            patient_name=patientName
        )

        # Save Patches to database
        patches_for_db = []
        for p in patches:
            patches_for_db.append({
                "filename": p["filename"],
                "url": f"/data/{case_id}/{p['filename']}",
                "x": p["x"],
                "y": p["y"],
                "region": p.get("region_index", p.get("region", 0)),
                "tissue_percentage": p.get("tissue_percentage", 0.0)
            })
        database.save_extracted_patches(case_id, patches_for_db)

        # Clean up temporary WSI slide file
        if temp_slide_path and os.path.exists(temp_slide_path):
            os.remove(temp_slide_path)

        return {
            "success": True,
            "caseId": case_id,
            "patientName": patientName,
            "examType": examType,
            "status": "Created",
            "thumbnailUrl": thumbnail_url,
            "overlayUrl": overlay_url,
            "patches": patches_for_db
        }

    except Exception as e:
        traceback.print_exc()
        if temp_slide_path and os.path.exists(temp_slide_path):
            os.remove(temp_slide_path)
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/cases/cleanup")
async def cleanup_cases():
    try:
        clear_session_cases()
        return {"success": True, "message": "All session cases and files cleaned up successfully."}
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))

@app.put("/api/cases/{case_id}/patches")
async def update_case_patches(case_id: str, request: Request):
    try:
        payload = await request.json()
        patches = payload.get("patches", [])
        for p in patches:
            database.update_patch_selection(case_id, p["filename"], p["selected"])
        database.update_case_status(case_id, "Patches_Curated")
        return {"success": True, "status": "Patches_Curated"}
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/cases/{case_id}/classify-hotspots")
async def classify_hotspots(case_id: str):
    try:
        case_data = database.get_case(case_id)
        if not case_data:
            raise HTTPException(status_code=404, detail="Case not found")
        
        # Clear previous findings
        database.clear_findings(case_id)
        
        patches = database.get_case_patches(case_id)
        selected_patches = [p for p in patches if p["selected"]]
        
        visual_findings = []
        analysis_dir = f"static/data/{case_id}"
        
        for p in selected_patches:
            patch_path = os.path.join(analysis_dir, p["filename"])
            if not os.path.exists(patch_path):
                # Try fallback
                patch_path = os.path.join("static", p["url"].lstrip("/"))
                
            if os.path.exists(patch_path):
                with open(patch_path, "rb") as pf:
                    p_bytes = pf.read()
                findings = run_medsiglip_vision(p_bytes, case_data["exam_type"])
                findings["patch_id"] = p["filename"]
                visual_findings.append(findings)
            else:
                # Mock result
                findings = get_mock_vision_result(case_data["exam_type"])
                findings["patch_id"] = p["filename"]
                visual_findings.append(findings)
                
        database.save_initial_findings(case_id, visual_findings)
        database.update_case_status(case_id, "Findings_Classified")
        
        return {
            "success": True,
            "status": "Findings_Classified",
            "findings": database.get_case_findings(case_id)
        }
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))

@app.put("/api/cases/{case_id}/findings")
async def update_case_findings(case_id: str, request: Request):
    try:
        payload = await request.json()
        findings = payload.get("findings", [])
        for f in findings:
            patch_filename = f.get("patch_filename")
            valid_cols = ["mitotic_count", "nuclear_pleomorphism", "tubule_formation", 
                        "staining_intensity", "percentage_positive", "metastasis_present", 
                        "deposit_type", "extracapsular_extension"]
            override_dict = {k: v for k, v in f.items() if k in valid_cols}
            database.update_finding_overrides(case_id, patch_filename, override_dict)
            
        database.update_case_status(case_id, "Findings_Verified")
        return {"success": True, "status": "Findings_Verified"}
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/cases/{case_id}/synthesize")
async def synthesize_report(case_id: str):
    try:
        case_data = database.get_case(case_id)
        if not case_data:
            raise HTTPException(status_code=404, detail="Case not found")
            
        findings = database.get_case_findings(case_id)
        
        # Format for synthesis
        visual_findings = []
        for f in findings:
            f_copy = dict(f)
            f_copy["patch_id"] = f["patch_filename"]
            visual_findings.append(f_copy)
            
        # Find first selected patch bytes
        patches = database.get_case_patches(case_id)
        selected_patches = [p for p in patches if p["selected"]]
        primary_patch_bytes = b""
        
        p = None
        if selected_patches:
            p = selected_patches[0]
        elif patches:
            p = patches[0]
            
        if p:
            patch_path = os.path.join("static", p["url"].lstrip("/"))
            if os.path.exists(patch_path):
                with open(patch_path, "rb") as pf:
                    primary_patch_bytes = pf.read()
                    
        report_markdown = run_medgemma_synthesis(
            case_data["exam_type"],
            visual_findings,
            case_data["patient_history"],
            primary_patch_bytes
        )
        
        database.save_case_report(case_id, report_markdown)
        database.update_case_status(case_id, "Report_Drafted")
        
        return {
            "success": True,
            "status": "Report_Drafted",
            "report_markdown": report_markdown
        }
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))

@app.put("/api/cases/{case_id}/report")
async def update_case_report(case_id: str, request: Request):
    try:
        payload = await request.json()
        report_markdown = payload.get("report_markdown", "")
        database.save_case_report(case_id, report_markdown)
        return {"success": True}
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/cases/{case_id}/finalize")
async def finalize_case(case_id: str):
    try:
        database.update_case_status(case_id, "Finalized")
        return {"success": True, "status": "Finalized"}
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))

# Redirect root path to our index page
@app.get("/")
async def get_index():
    return FileResponse("static/index.html")

if __name__ == "__main__":
    import uvicorn
    # Run uvicorn server on port 8000
    uvicorn.run(app, host="127.0.0.1", port=8000)
