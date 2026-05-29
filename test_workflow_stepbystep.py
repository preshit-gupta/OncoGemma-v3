import requests
import os
import sys
import json
from PIL import Image

def run_step_by_step_test():
    base_url = "http://127.0.0.1:8000"
    
    # 1. Create a dummy image
    test_image_path = "dummy_test_hns.png"
    img = Image.new("RGB", (256, 256), color="red")
    img.save(test_image_path)
    print("Created dummy test image.")

    try:
        # Test Sample Case creation
        print("\n--- Testing Ingest Case from Sample ---")
        sample_url = f"{base_url}/api/cases/create"
        sample_data = {
            'examType': 'H&E',
            'patientName': 'Sample Test Patient',
            'patientReport': 'Clinical history: suspected tumor in left breast.',
            'sampleId': 'sample_he'
        }
        resp_sample = requests.post(sample_url, data=sample_data)
        print(f"Sample Ingestion Status Code: {resp_sample.status_code}")
        if resp_sample.status_code != 200:
            print("Failed at Sample Case Ingestion:", resp_sample.text)
            return False
        
        sample_case = resp_sample.json()
        sample_case_id = sample_case.get("caseId")
        print(f"SUCCESS: Created sample case with ID: {sample_case_id}")
        print(f"Sample Case patches: {len(sample_case.get('patches', []))}")
        
        # Test Cleanup
        print("\n--- Testing API Cleanup ---")
        cleanup_resp = requests.post(f"{base_url}/api/cases/cleanup")
        print(f"Cleanup Status Code: {cleanup_resp.status_code}")
        if cleanup_resp.status_code != 200:
            print("Failed Cleanup API:", cleanup_resp.text)
            return False
        print("Cleanup response message:", cleanup_resp.json().get("message"))

        # Step 1: Create Case
        print("\n--- Testing Step 1: Ingest Case ---")
        url = f"{base_url}/api/cases/create"
        data = {
            'examType': 'H&E',
            'patientName': 'Integration Test Patient',
            'patientReport': 'Clinical history: suspected tumor in left breast.',
            'originalFileName': 'dummy_test_hns.png'
        }
        
        with open(test_image_path, 'rb') as img_file:
            files = {
                'image': ('dummy_test_hns.png', img_file, 'image/png')
            }
            resp = requests.post(url, files=files, data=data)
            
        print(f"Status Code: {resp.status_code}")
        if resp.status_code != 200:
            print("Failed at Case Creation:", resp.text)
            return False
            
        case_data = resp.json()
        case_id = case_data.get("caseId")
        print(f"SUCCESS: Created case with ID: {case_id}")
        print(f"Initial Status: {case_data.get('status')}")
        print(f"Patches extracted: {len(case_data.get('patches', []))}")

        # Step 2: Get Cases List & Get Case Details
        print("\n--- Testing GET Cases & Details ---")
        # List all cases
        list_resp = requests.get(f"{base_url}/api/cases")
        if list_resp.status_code != 200:
            print("Failed to get cases list")
            return False
        cases_list = list_resp.json()
        found_case = any(c["id"] == case_id for c in cases_list)
        print(f"Case ID in /api/cases list: {found_case}")
        
        # Get details
        details_resp = requests.get(f"{base_url}/api/cases/{case_id}")
        if details_resp.status_code != 200:
            print("Failed to get case details")
            return False
        details_data = details_resp.json()
        print(f"Details Status: {details_data['case']['status']}")
        
        # Step 3: Put Patches Selection (Curation)
        print("\n--- Testing Step 2: ROI Curation (Keep/Exclude) ---")
        patches = details_data.get("patches", [])
        if not patches:
            print("No patches found in details")
            return False
            
        curation_data = {
            "patches": [{"filename": p["filename"], "selected": True} for p in patches]
        }
        curation_resp = requests.put(f"{base_url}/api/cases/{case_id}/patches", json=curation_data)
        print(f"Curation Status Code: {curation_resp.status_code}")
        if curation_resp.status_code != 200:
            print("Failed curation PUT")
            return False
        print("Curation status:", curation_resp.json().get("status"))

        # Step 4: Post Classify Hotspots
        print("\n--- Testing Step 2: Classify Hotspots ---")
        classify_resp = requests.post(f"{base_url}/api/cases/{case_id}/classify-hotspots")
        print(f"Classify Status Code: {classify_resp.status_code}")
        if classify_resp.status_code != 200:
            print("Failed classification POST")
            return False
        classify_data = classify_resp.json()
        print("Classify status:", classify_data.get("status"))
        print("AI computed findings count:", len(classify_data.get("findings", [])))

        # Step 5: Put Findings (Pathologist Overrides)
        print("\n--- Testing Step 3: Pathologist Overrides ---")
        findings = classify_data.get("findings", [])
        if not findings:
            print("No findings found to override")
            return False
            
        override_data = {
            "findings": [
                {
                    "patch_filename": f["patch_filename"],
                    "mitotic_count": 8,
                    "nuclear_pleomorphism": "high",
                    "tubule_formation": "none"
                }
                for f in findings
            ]
        }
        override_resp = requests.put(f"{base_url}/api/cases/{case_id}/findings", json=override_data)
        print(f"Override Status Code: {override_resp.status_code}")
        if override_resp.status_code != 200:
            print("Failed overrides PUT")
            return False
        print("Override status:", override_resp.json().get("status"))

        # Step 6: Post Synthesize Report (MedGemma Synthesis)
        print("\n--- Testing Step 4: Report Synthesis ---")
        synthesis_resp = requests.post(f"{base_url}/api/cases/{case_id}/synthesize")
        print(f"Synthesis Status Code: {synthesis_resp.status_code}")
        if synthesis_resp.status_code != 200:
            print("Failed synthesis POST")
            return False
        synthesis_data = synthesis_resp.json()
        print("Synthesis status:", synthesis_data.get("status"))
        print(f"Generated report character count: {len(synthesis_data.get('report_markdown', ''))}")

        # Step 7: Put Report Edit
        print("\n--- Testing Step 4: Report Editing ---")
        report_edit_data = {
            "report_markdown": synthesis_data.get("report_markdown", "") + "\n\n***Pathologist Manual Note: Verified by integration test script.***"
        }
        report_edit_resp = requests.put(f"{base_url}/api/cases/{case_id}/report", json=report_edit_data)
        print(f"Report Edit Status Code: {report_edit_resp.status_code}")
        if report_edit_resp.status_code != 200:
            print("Failed report edit PUT")
            return False

        # Step 8: Post Finalize Case
        print("\n--- Testing Step 4: Finalize Case ---")
        finalize_resp = requests.post(f"{base_url}/api/cases/{case_id}/finalize")
        print(f"Finalize Status Code: {finalize_resp.status_code}")
        if finalize_resp.status_code != 200:
            print("Failed finalize POST")
            return False
        print("Finalized status:", finalize_resp.json().get("status"))

        # Double check details again
        final_details_resp = requests.get(f"{base_url}/api/cases/{case_id}")
        final_details = final_details_resp.json()
        print(f"Verified final DB status: {final_details['case']['status']}")
        print(f"Contains manual note: {'Verified by integration test script.' in final_details['case']['report_markdown']}")
        
        print("\n--- ALL WORKFLOW STEPS INTEGRATION TESTS PASSED SUCCESSFULLY! ---")
        return True

    except Exception as e:
        print(f"Test execution encountered exception: {e}")
        return False
    finally:
        # Clean up
        if os.path.exists(test_image_path):
            os.remove(test_image_path)

if __name__ == "__main__":
    success = run_step_by_step_test()
    sys.exit(0 if success else 1)
