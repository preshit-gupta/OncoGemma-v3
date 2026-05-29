/* OncoGemma Pathology Copilot Interface Controller - v3 */

document.addEventListener("DOMContentLoaded", () => {
    // Initialize Lucide Icons
    lucide.createIcons();

    // Application State Variables
    let cases = [];
    let activeCaseId = null;
    let activeCase = null;
    let selectedSlideFile = null;
    let selectedPdfFile = null;
    let activeProtocol = "H&E";
    let selectedSampleId = null; // Track loaded permanent sample WSI

    // DOM Elements - Case Navigator Sidebar
    const casesListContainer = document.getElementById("cases-list");
    const caseSearchInput = document.getElementById("case-search");
    const protocolFilter = document.getElementById("protocol-filter");
    const statusFilter = document.getElementById("status-filter");
    const newCaseBtn = document.getElementById("new-case-btn");
    const clearSessionBtn = document.getElementById("clear-session-btn");
    const sampleLoadButtons = document.querySelectorAll(".sample-load-btn");

    // DOM Elements - Workbench Header & Tabs
    const activeCaseTitle = document.getElementById("active-case-title");
    const activeCaseMeta = document.getElementById("active-case-meta");
    const workflowTabs = document.querySelectorAll(".step-tab");

    // DOM Elements - Step 1: Ingestion Panel
    const ingestionForm = document.getElementById("ingestion-form");
    const patientNameInput = document.getElementById("patient-name-input");
    const patientNotesInput = document.getElementById("patient-notes");
    const dropzone = document.getElementById("dropzone");
    const dropzoneText = document.getElementById("dropzone-text");
    const slideFileInput = document.getElementById("slide-file");
    const pdfFileInput = document.getElementById("pdf-file");
    const pdfBtnLabel = document.getElementById("pdf-btn-label");
    const submitBtn = document.getElementById("submit-btn");
    const protocolButtons = document.querySelectorAll(".segment-btn");
    const ingestProgressContainer = document.getElementById("ingest-progress-container");
    const ingestProgressBar = document.getElementById("ingest-progress-bar");
    const ingestProgressStatus = document.getElementById("ingest-progress-status");

    // DOM Elements - Step 2: Curation Panel
    const curationOverlayViewer = document.getElementById("curation-overlay-viewer");
    const curationPatchViewer = document.getElementById("curation-patch-viewer");
    const curationPatchCoords = document.getElementById("curation-patch-coords");
    const curationGrid = document.getElementById("curation-grid");
    const saveCurationBtn = document.getElementById("save-curation-btn");
    const previewPatchTitle = document.getElementById("preview-patch-title");

    // DOM Elements - Step 3: AI Findings Overrides
    const findingsCardsList = document.getElementById("findings-cards-list");
    const saveFindingsBtn = document.getElementById("save-findings-btn");

    // DOM Elements - Step 4: Sign-off Panel
    const reportEditorTextarea = document.getElementById("report-editor-textarea");
    const reportLivePreview = document.getElementById("report-live-preview");
    const finalizeReportBtn = document.getElementById("finalize-report-btn");
    const downloadPdfBtn = document.getElementById("download-pdf-btn");
    const reportPrintContainer = document.getElementById("report-print-container");

    // --- CASE NAVIGATOR & FILTERS ---

    // Load cases list on initialization
    async function loadCases() {
        try {
            const response = await fetch("/api/cases");
            if (!response.ok) throw new Error("Failed to load cases.");
            cases = await response.json();
            renderCasesList();
        } catch (error) {
            console.error("Load cases error:", error);
        }
    }

    // Render case cards in the sidebar navigator
    function renderCasesList() {
        casesListContainer.innerHTML = "";
        
        const searchKeyword = caseSearchInput.value.toLowerCase();
        const protocolVal = protocolFilter.value;
        const statusVal = statusFilter.value;

        // Apply filters
        const filtered = cases.filter(c => {
            const matchesSearch = c.patient_name.toLowerCase().includes(searchKeyword) || c.id.toLowerCase().includes(searchKeyword);
            const matchesProtocol = !protocolVal || c.exam_type.includes(protocolVal);
            const matchesStatus = !statusVal || c.status === statusVal;
            return matchesSearch && matchesProtocol && matchesStatus;
        });

        if (filtered.length === 0) {
            casesListContainer.innerHTML = '<div class="empty-list-placeholder">No cases found</div>';
            return;
        }

        filtered.forEach(c => {
            const card = document.createElement("div");
            card.className = `case-card ${activeCaseId === c.id ? 'active' : ''}`;
            
            // Format dates
            let formattedDate = c.created_at || "Just now";
            
            card.innerHTML = `
                <div class="case-card-header">
                    <div class="case-patient-name">${escapeHtml(c.patient_name)}</div>
                    <span class="case-protocol-tag">${c.exam_type}</span>
                </div>
                <div class="case-card-body">
                    <span class="case-date">${formattedDate}</span>
                    <span class="status-badge status-${c.status.toLowerCase()}">${c.status.replace('_', ' ')}</span>
                </div>
            `;

            card.addEventListener("click", () => {
                selectCase(c.id);
            });

            casesListContainer.appendChild(card);
        });
    }

    // Set listeners for filters
    caseSearchInput.addEventListener("input", renderCasesList);
    protocolFilter.addEventListener("change", renderCasesList);
    statusFilter.addEventListener("change", renderCasesList);

    // Click handler for selecting an existing case
    async function selectCase(caseId) {
        activeCaseId = caseId;
        renderCasesList();

        try {
            const response = await fetch(`/api/cases/${caseId}`);
            if (!response.ok) throw new Error("Failed to load case details.");
            activeCase = await response.json();

            // Update Workbench Header
            activeCaseTitle.innerText = activeCase.case.patient_name;
            activeCaseMeta.innerHTML = `Case ID: <strong style="color:var(--primary-teal);">${activeCase.case.id}</strong> | Protocol: <strong>${activeCase.case.exam_type}</strong> | Status: <strong style="color:var(--primary-teal);">${activeCase.case.status.replace('_', ' ')}</strong>`;

            // Reset step indicators accessibility based on case status
            updateWorkflowTabsLockState();

            // Direct route user to the logical panel based on the status
            const status = activeCase.case.status;
            if (status === "Created") {
                switchToStep(2);
            } else if (status === "Patches_Curated") {
                switchToStep(2);
            } else if (status === "Findings_Classified") {
                switchToStep(3);
            } else if (status === "Findings_Verified") {
                switchToStep(3);
            } else if (status === "Report_Drafted") {
                switchToStep(4);
            } else if (status === "Finalized") {
                switchToStep(4);
            }

        } catch (error) {
            console.error("Select case error:", error);
            alert(`Could not load case details:\n${error.message}`);
        }
    }

    // Enable/disable tabs depending on the stage of the case
    function updateWorkflowTabsLockState() {
        if (!activeCaseId) {
            // New Case mode: only step 1 is enabled
            workflowTabs.forEach((tab, index) => {
                if (index === 0) {
                    tab.removeAttribute("disabled");
                } else {
                    tab.setAttribute("disabled", "true");
                }
            });
            return;
        }

        const status = activeCase.case.status;

        // Step 1: Ingest - disabled for existing cases to lock records
        document.getElementById("step-tab-1").setAttribute("disabled", "true");

        // Step 2: Curation - allowed if patches are uploaded
        if (["Created", "Patches_Curated", "Findings_Classified", "Findings_Verified", "Report_Drafted", "Finalized"].includes(status)) {
            document.getElementById("step-tab-2").removeAttribute("disabled");
        } else {
            document.getElementById("step-tab-2").setAttribute("disabled", "true");
        }

        // Step 3: Findings - allowed if findings have been computed
        if (["Findings_Classified", "Findings_Verified", "Report_Drafted", "Finalized"].includes(status)) {
            document.getElementById("step-tab-3").removeAttribute("disabled");
        } else {
            document.getElementById("step-tab-3").setAttribute("disabled", "true");
        }

        // Step 4: Sign-off - allowed if report has been generated
        if (["Report_Drafted", "Finalized"].includes(status)) {
            document.getElementById("step-tab-4").removeAttribute("disabled");
        } else {
            document.getElementById("step-tab-4").setAttribute("disabled", "true");
        }
    }

    // Switching panels logic
    function switchToStep(stepNumber) {
        // Remove active states
        document.querySelectorAll(".workflow-panel").forEach(p => p.classList.remove("active"));
        workflowTabs.forEach(t => t.classList.remove("active"));

        // Add active states
        document.getElementById(`panel-step-${stepNumber}`).classList.add("active");
        document.getElementById(`step-tab-${stepNumber}`).classList.add("active");

        // Render contents of step pane
        if (stepNumber === 2) {
            renderCurationPane();
        } else if (stepNumber === 3) {
            renderFindingsPane();
        } else if (stepNumber === 4) {
            renderSignOffPane();
        }
    }

    // Click handler for tab list
    workflowTabs.forEach(tab => {
        tab.addEventListener("click", () => {
            const targetStep = parseInt(tab.getAttribute("data-step"));
            switchToStep(targetStep);
        });
    });

    // "New Case" button handler
    newCaseBtn.addEventListener("click", () => {
        activeCaseId = null;
        activeCase = null;
        selectedSlideFile = null;
        selectedPdfFile = null;
        selectedSampleId = null; // Reset sample WSI

        // Reset sidebar active class
        document.querySelectorAll(".case-card").forEach(c => c.classList.remove("active"));

        // Reset header
        activeCaseTitle.innerText = "New Pathology Review";
        activeCaseMeta.innerText = "Select or create a patient case to begin";

        // Reset ingestion fields
        patientNameInput.value = "";
        patientNotesInput.value = "";
        slideFileInput.value = "";
        pdfFileInput.value = "";
        pdfBtnLabel.innerText = "Browse PDF";
        pdfBtnLabel.style = "";
        dropzoneText.innerText = "Click or drag WSI slide here";
        dropzone.classList.remove("has-file");
        dropzone.querySelector(".upload-icon-box").innerHTML = '<i data-lucide="upload-cloud"></i>';
        
        ingestProgressContainer.style.display = "none";
        submitBtn.removeAttribute("disabled");
        validateForm();

        // Lock steps 2, 3, 4
        updateWorkflowTabsLockState();
        switchToStep(1);
        lucide.createIcons();
    });

    // Clear Session handler
    clearSessionBtn.addEventListener("click", async () => {
        const confirmed = confirm("Are you sure you want to clear all active session cases and files? This action will reset your workspace.");
        if (!confirmed) return;
        
        try {
            const res = await fetch("/api/cases/cleanup", { method: "POST" });
            if (!res.ok) throw new Error("Failed to clear session data.");
            
            // Reset view
            newCaseBtn.click();
            await loadCases();
            alert("Session cases and files deleted successfully.");
        } catch (err) {
            console.error(err);
            alert("Error clearing session: " + err.message);
        }
    });

    // Load sample slide handler
    sampleLoadButtons.forEach(btn => {
        btn.addEventListener("click", () => {
            const sample = btn.getAttribute("data-sample");
            selectedSampleId = sample;
            
            if (sample === "sample_he") {
                patientNameInput.value = "Eleanor Vance (Sample H&E)";
                patientNotesInput.value = "Patient is a 62-year-old female presenting with a 2.5cm hard lump in the upper outer quadrant of the left breast. Core biopsy requested for Nottingham histologic grade assessment.";
                activeProtocol = "H&E";
                protocolButtons.forEach(b => {
                    b.classList.toggle("active", b.getAttribute("data-exam") === "H&E");
                });
            } else if (sample === "sample_ihc") {
                patientNameInput.value = "Marcus Miller (Sample IHC)";
                patientNotesInput.value = "Specimen consists of left breast tissue, status post-lumpectomy for invasive ductal carcinoma. Requesting immunohistochemical profiling for Estrogen Receptor (ER), Progesterone Receptor (PR), and HER2/neu markers.";
                activeProtocol = "IHC";
                protocolButtons.forEach(b => {
                    b.classList.toggle("active", b.getAttribute("data-exam") === "IHC");
                });
            } else if (sample === "sample_slnb") {
                patientNameInput.value = "Clara Oswald (Sample Lymph Node)";
                patientNotesInput.value = "Sentinel lymph node biopsy (SLNB) from left axilla of a 47-year-old female diagnosed with invasive breast carcinoma. Rule out metastatic tumor deposits and extracapsular extension.";
                activeProtocol = "Lymph Node (SLNB)";
                protocolButtons.forEach(b => {
                    b.classList.toggle("active", b.getAttribute("data-exam") === "Lymph Node (SLNB)");
                });
            }
            
            validateForm();
            
            // Submit immediately to make it instant quick-test!
            submitBtn.click();
        });
    });


    // --- STEP 1: INGESTION CONTROLLER ---

    dropzone.addEventListener("click", () => {
        slideFileInput.click();
    });

    slideFileInput.addEventListener("click", (e) => {
        e.stopPropagation();
    });

    slideFileInput.addEventListener("change", (e) => {
        handleFileSelect(e.target.files[0]);
    });

    dropzone.addEventListener("dragover", (e) => {
        e.preventDefault();
        dropzone.classList.add("dragover");
    });

    dropzone.addEventListener("dragleave", () => {
        dropzone.classList.remove("dragover");
    });

    dropzone.addEventListener("drop", (e) => {
        e.preventDefault();
        dropzone.classList.remove("dragover");
        handleFileSelect(e.dataTransfer.files[0]);
    });

    function handleFileSelect(file) {
        if (!file) return;
        selectedSlideFile = file;
        dropzone.classList.add("has-file");
        dropzoneText.innerText = `Slide: ${file.name} (${formatBytes(file.size)})`;
        dropzone.querySelector(".upload-icon-box").innerHTML = '<i data-lucide="check-circle-2" style="stroke: var(--primary-teal)"></i>';
        validateForm();
        lucide.createIcons();
    }

    pdfFileInput.addEventListener("change", (e) => {
        const file = e.target.files[0];
        if (file) {
            selectedPdfFile = file;
            pdfBtnLabel.innerText = `Dossier: ${file.name.substring(0, 15)}...`;
            pdfBtnLabel.style.backgroundColor = "rgba(13, 245, 227, 0.08)";
            pdfBtnLabel.style.color = "var(--primary-teal)";
            pdfBtnLabel.style.borderColor = "rgba(13, 245, 227, 0.2)";
        }
    });

    protocolButtons.forEach(btn => {
        btn.addEventListener("click", () => {
            protocolButtons.forEach(b => b.classList.remove("active"));
            btn.classList.add("active");
            activeProtocol = btn.getAttribute("data-exam");
        });
    });

    function validateForm() {
        if ((selectedSlideFile || selectedSampleId) && patientNameInput.value.trim() !== "") {
            submitBtn.removeAttribute("disabled");
        } else {
            submitBtn.setAttribute("disabled", "true");
        }
    }

    patientNameInput.addEventListener("input", validateForm);

    // Form Submission (Submit Slide + Patient Info)
    ingestionForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        if (!selectedSlideFile && !selectedSampleId) return;

        submitBtn.setAttribute("disabled", "true");
        ingestProgressContainer.style.display = "block";
        
        let gcsFileName = null;
        let uploadCompleted = false;

        try {
            // Upload progress simulator
            setIngestProgress(10, selectedSampleId ? "Loading slide sample..." : "Uploading slide image...");

            // 1. Direct upload direct to GCS for SVS WSIs
            if (!selectedSampleId && selectedSlideFile && selectedSlideFile.name.toLowerCase().endsWith(".svs")) {
                setIngestProgress(20, "Acquiring GCS signed URL...");
                const urlResponse = await fetch("/api/get-upload-url", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({
                        filename: selectedSlideFile.name,
                        contentType: selectedSlideFile.type || "application/octet-stream"
                    })
                });

                if (!urlResponse.ok) throw new Error("Could not acquire GCS upload URL.");
                const urlData = await urlResponse.json();
                gcsFileName = urlData.gcsFileName;

                setIngestProgress(35, "Streaming pyramidal pixels to cloud cache...");
                const gcsUploadResponse = await fetch(urlData.url, {
                    method: "PUT",
                    headers: { "Content-Type": selectedSlideFile.type || "application/octet-stream" },
                    body: selectedSlideFile
                });

                if (!gcsUploadResponse.ok) throw new Error("WSI direct upload to GCS bucket failed.");
                uploadCompleted = true;
            }

            setIngestProgress(55, selectedSampleId ? "Copying slide sample hotspots..." : "Slide uploaded. Starting OpenSlide tissue extraction on server...");
            
            // 2. Assemble creation payload
            const formData = new FormData();
            formData.append("examType", activeProtocol);
            formData.append("patientName", patientNameInput.value);
            formData.append("patientReport", patientNotesInput.value);
            if (selectedPdfFile) {
                formData.append("patientPdf", selectedPdfFile);
            }
            
            if (selectedSampleId) {
                formData.append("sampleId", selectedSampleId);
            } else {
                formData.append("originalFileName", selectedSlideFile.name);
                if (gcsFileName && uploadCompleted) {
                    formData.append("gcsFileName", gcsFileName);
                } else {
                    formData.append("image", selectedSlideFile);
                }
            }

            // Fake timer to simulate patch extraction (ranges 60% to 90%)
            let fakeProgress = 60;
            const progressTimer = setInterval(() => {
                if (fakeProgress < 90) {
                    fakeProgress += 5;
                    setIngestProgress(fakeProgress, "Segmenting tissue boundaries and extracting 20 dense regions...");
                }
            }, 1500);

            // Call backend create-case endpoint
            const createResponse = await fetch("/api/cases/create", {
                method: "POST",
                body: formData
            });

            clearInterval(progressTimer);

            if (!createResponse.ok) {
                const err = await createResponse.json();
                throw new Error(err.detail || "Ingestion pipeline failed.");
            }

            const data = await createResponse.json();
            setIngestProgress(100, "Ingestion and ROI extraction complete.");

            // Refresh cases list, select new case and transition
            await loadCases();
            setTimeout(() => {
                selectCase(data.caseId);
            }, 500);

        } catch (error) {
            console.error("Ingestion error:", error);
            alert(`Ingestion failed:\n${error.message}`);
            submitBtn.removeAttribute("disabled");
            ingestProgressContainer.style.display = "none";
        }
    });

    function setIngestProgress(pct, status) {
        ingestProgressBar.style.width = `${pct}%`;
        ingestProgressStatus.innerText = status;
    }


    // --- STEP 2: ROI CURATION PANEL CONTROLLER ---

    // Render step 2 contents
    function renderCurationPane() {
        if (!activeCase) return;

        // Slide map overlay
        curationOverlayViewer.src = activeCase.case.slide_name.toLowerCase().endsWith(".svs") 
            ? `/data/${activeCase.case.id}/slide_overlay.png` 
            : `/data/${activeCase.case.id}/slide_thumbnail.png`;

        // Render patch grid
        curationGrid.innerHTML = "";
        const patches = activeCase.patches || [];

        if (patches.length === 0) {
            curationGrid.innerHTML = '<div class="empty-list-placeholder">No patches extracted for this case.</div>';
            return;
        }

        // Display first patch as default in preview pane
        selectCurationPatch(patches[0]);

        patches.forEach((patch, idx) => {
            const card = document.createElement("div");
            card.className = `patch-card ${patch.selected ? '' : 'excluded'}`;
            card.dataset.filename = patch.filename;

            card.innerHTML = `
                <div class="patch-num-badge">#${idx + 1}</div>
                <div class="patch-img-box">
                    <img src="${patch.url}" alt="Crop ${idx}">
                </div>
                <div class="patch-card-meta">Cov: ${(patch.tissue_percentage * 100).toFixed(0)}%</div>
                <button type="button" class="btn-toggle-keep">
                    ${patch.selected ? 'Exclude Field' : 'Include Field'}
                </button>
            `;

            // Hover: updates the preview panel on left
            card.addEventListener("mouseenter", () => {
                document.querySelectorAll(".patch-card").forEach(c => c.classList.remove("active-preview"));
                card.classList.add("active-preview");
                selectCurationPatch(patch);
            });

            // Keep/Exclude Toggle button listener
            const toggleBtn = card.querySelector(".btn-toggle-keep");
            toggleBtn.addEventListener("click", (e) => {
                e.stopPropagation();
                patch.selected = !patch.selected;
                
                // Visually toggle classes
                card.className = `patch-card ${patch.selected ? 'active-preview' : 'excluded'}`;
                toggleBtn.innerText = patch.selected ? 'Exclude Field' : 'Include Field';
            });

            curationGrid.appendChild(card);
        });
    }

    function selectCurationPatch(patch) {
        curationPatchViewer.src = patch.url;
        curationPatchCoords.innerText = `Coordinate: [x=${patch.x}, y=${patch.y}] | Coverage: ${(patch.tissue_percentage * 100).toFixed(0)}%`;
        previewPatchTitle.innerText = `Active Magnification Crop (${patch.filename})`;
    }

    // Save selection state and classify selected patches
    saveCurationBtn.addEventListener("click", async () => {
        if (!activeCaseId || !activeCase) return;

        saveCurationBtn.setAttribute("disabled", "true");
        saveCurationBtn.innerHTML = '<i class="animate-spin" data-lucide="loader-2"></i> Classification in progress...';
        lucide.createIcons();

        try {
            // 1. PUT patch selections to database
            const selectionPayload = {
                patches: activeCase.patches.map(p => ({
                    filename: p.filename,
                    selected: p.selected ? true : false
                }))
            };

            const putResponse = await fetch(`/api/cases/${activeCaseId}/patches`, {
                method: "PUT",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(selectionPayload)
            });

            if (!putResponse.ok) throw new Error("Failed to save patch selections.");

            // Verify that at least one patch is kept before starting classification
            const selectedCount = activeCase.patches.filter(p => p.selected).length;
            if (selectedCount === 0) {
                alert("Please select at least 1 tissue hotspot to run AI classification.");
                saveCurationBtn.removeAttribute("disabled");
                saveCurationBtn.innerHTML = '<i data-lucide="chevron-right"></i> Save & Classify Hotspots';
                lucide.createIcons();
                return;
            }

            // 2. POST classification triggering vision model on kept patches
            const classifyResponse = await fetch(`/api/cases/${activeCaseId}/classify-hotspots`, {
                method: "POST"
            });

            if (!classifyResponse.ok) throw new Error("Classification endpoint returned an error.");
            const classifyResult = await classifyResponse.json();

            // Update local case state, load list, update tabs state and transition
            await loadCases();
            await selectCase(activeCaseId);
            switchToStep(3);

        } catch (error) {
            console.error("Save curation error:", error);
            alert(`Curation step failed:\n${error.message}`);
        } finally {
            saveCurationBtn.removeAttribute("disabled");
            saveCurationBtn.innerHTML = '<i data-lucide="chevron-right"></i> Save & Classify Hotspots';
            lucide.createIcons();
        }
    });


    // --- STEP 3: AI FINDINGS OVERRIDES PANEL CONTROLLER ---

    function renderFindingsPane() {
        if (!activeCase) return;

        findingsCardsList.innerHTML = "";
        
        // Load findings (only for selected patches)
        const findings = activeCase.findings || [];
        const examType = activeCase.case.exam_type;

        if (findings.length === 0) {
            findingsCardsList.innerHTML = '<div class="empty-list-placeholder">No visual findings computed. Try returning to Step 2 to curate and classify hotspots.</div>';
            return;
        }

        findings.forEach((f, idx) => {
            const card = document.createElement("div");
            card.className = "finding-patch-card";
            card.dataset.filename = f.patch_filename;

            // Generate patch URL
            const patchUrl = `/data/${activeCase.case.id}/${f.patch_filename}`;

            let inputsHtml = "";
            if (examType === "H&E") {
                inputsHtml = `
                    <div class="override-form-group">
                        <label>Mitotic Count (Abnormal figures per 10 HPFs)</label>
                        <input type="number" class="override-input mitotic-count-input" value="${f.mitotic_count}" min="0">
                    </div>
                    <div class="override-form-group">
                        <label>Nuclear Pleomorphism (Cellular Atypia)</label>
                        <select class="override-select nuclear-select">
                            <option value="low" ${f.nuclear_pleomorphism === 'low' ? 'selected' : ''}>Low (Grade 1)</option>
                            <option value="moderate" ${f.nuclear_pleomorphism === 'moderate' ? 'selected' : ''}>Moderate (Grade 2)</option>
                            <option value="high" ${f.nuclear_pleomorphism === 'high' ? 'selected' : ''}>High (Grade 3)</option>
                        </select>
                    </div>
                    <div class="override-form-group">
                        <label>Tubular / Glandular Differentiation</label>
                        <select class="override-select tubule-select">
                            <option value="moderate" ${f.tubule_formation === 'moderate' ? 'selected' : ''}>Moderate (>10% but <75% tubules)</option>
                            <option value="minimal" ${f.tubule_formation === 'minimal' ? 'selected' : ''}>Minimal (<10% tubules)</option>
                            <option value="none" ${f.tubule_formation === 'none' ? 'selected' : ''}>None (solid sheets)</option>
                        </select>
                    </div>
                `;
            } else if (examType === "IHC") {
                inputsHtml = `
                    <div class="override-form-group">
                        <label>Staining Intensity (0-3)</label>
                        <select class="override-select staining-select">
                            <option value="0" ${f.staining_intensity === '0' ? 'selected' : ''}>0 (Negative)</option>
                            <option value="1+" ${f.staining_intensity === '1+' ? 'selected' : ''}>1+ (Weak membranous/nuclear)</option>
                            <option value="2+" ${f.staining_intensity === '2+' ? 'selected' : ''}>2+ (Moderate)</option>
                            <option value="3+" ${f.staining_intensity === '3+' ? 'selected' : ''}>3+ (Strong complete membrane)</option>
                        </select>
                    </div>
                    <div class="override-form-group">
                        <label>Percentage Positive Tumor Nuclei (%)</label>
                        <input type="number" class="override-input percentage-input" value="${f.percentage_positive}" min="0" max="100">
                    </div>
                `;
            } else { // Lymph Node (SLNB)
                inputsHtml = `
                    <div class="override-form-group">
                        <div class="override-checkbox-wrapper">
                            <input type="checkbox" class="override-checkbox metastasis-checkbox" ${f.metastasis_present ? 'checked' : ''}>
                            <span class="checkbox-label">Metastasis Present</span>
                        </div>
                    </div>
                    <div class="override-form-group">
                        <label>Deposit Size Classification</label>
                        <select class="override-select deposit-select">
                            <option value="none" ${f.deposit_type === 'none' ? 'selected' : ''}>None</option>
                            <option value="isolated tumor cells" ${f.deposit_type === 'isolated tumor cells' ? 'selected' : ''}>Isolated Tumor Cells (<0.2 mm)</option>
                            <option value="micrometastasis" ${f.deposit_type === 'micrometastasis' ? 'selected' : ''}>Micrometastasis (0.2 - 2.0 mm)</option>
                            <option value="macrometastasis" ${f.deposit_type === 'macrometastasis' ? 'selected' : ''}>Macrometastasis (>2.0 mm)</option>
                        </select>
                    </div>
                    <div class="override-form-group">
                        <div class="override-checkbox-wrapper">
                            <input type="checkbox" class="override-checkbox extension-checkbox" ${f.extracapsular_extension ? 'checked' : ''}>
                            <span class="checkbox-label">Extracapsular Extension (ECE)</span>
                        </div>
                    </div>
                `;
            }

            card.innerHTML = `
                <div class="finding-patch-media">
                    <img class="finding-patch-img" src="${patchUrl}" alt="Patch">
                    <div class="finding-patch-label">Field ID: ${f.patch_filename}</div>
                </div>
                <div class="finding-patch-forms">
                    ${inputsHtml}
                </div>
            `;

            findingsCardsList.appendChild(card);
        });
    }

    // Save overrides and trigger MedGemma synthesis
    saveFindingsBtn.addEventListener("click", async () => {
        if (!activeCaseId || !activeCase) return;

        saveFindingsBtn.setAttribute("disabled", "true");
        saveFindingsBtn.innerHTML = '<i class="animate-spin" data-lucide="loader-2"></i> Synthesizing clinical report...';
        lucide.createIcons();

        try {
            // 1. Gather all inputs from DOM cards
            const updatedFindings = [];
            const cards = findingsCardsList.querySelectorAll(".finding-patch-card");
            const examType = activeCase.case.exam_type;

            cards.forEach(card => {
                const patchFilename = card.dataset.filename;
                const fData = { patch_filename: patchFilename };

                if (examType === "H&E") {
                    fData.mitotic_count = parseInt(card.querySelector(".mitotic-count-input").value) || 0;
                    fData.nuclear_pleomorphism = card.querySelector(".nuclear-select").value;
                    fData.tubule_formation = card.querySelector(".tubule-select").value;
                } else if (examType === "IHC") {
                    fData.staining_intensity = card.querySelector(".staining-select").value;
                    fData.percentage_positive = parseInt(card.querySelector(".percentage-input").value) || 0;
                } else {
                    fData.metastasis_present = card.querySelector(".metastasis-checkbox").checked;
                    fData.deposit_type = card.querySelector(".deposit-select").value;
                    fData.extracapsular_extension = card.querySelector(".extension-checkbox").checked;
                }

                updatedFindings.push(fData);
            });

            // 2. PUT overrides to database
            const overridesResponse = await fetch(`/api/cases/${activeCaseId}/findings`, {
                method: "PUT",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ findings: updatedFindings })
            });

            if (!overridesResponse.ok) throw new Error("Failed to save findings overrides.");

            // 3. POST trigger report synthesis (MedGemma)
            const synthesisResponse = await fetch(`/api/cases/${activeCaseId}/synthesize`, {
                method: "POST"
            });

            if (!synthesisResponse.ok) throw new Error("MedGemma report generation failed.");
            const synthesisResult = await synthesisResponse.json();

            // Refresh cases, details, and transition
            await loadCases();
            await selectCase(activeCaseId);
            switchToStep(4);

        } catch (error) {
            console.error("Save findings error:", error);
            alert(`Findings validation failed:\n${error.message}`);
        } finally {
            saveFindingsBtn.removeAttribute("disabled");
            saveFindingsBtn.innerHTML = '<i data-lucide="sparkles"></i> Verify & Synthesize Draft';
            lucide.createIcons();
        }
    });


    // --- STEP 4: REPORT SIGN-OFF & FINALIZATION CONTROLLER ---

    function renderSignOffPane() {
        if (!activeCase) return;

        const reportMd = activeCase.case.report_markdown || "";
        reportEditorTextarea.value = reportMd;
        
        // Renders live preview
        reportLivePreview.innerHTML = marked.parse(reportMd);

        // Lock editor if case status is finalized
        const isFinalized = activeCase.case.status === "Finalized";
        if (isFinalized) {
            reportEditorTextarea.setAttribute("disabled", "true");
            finalizeReportBtn.setAttribute("disabled", "true");
            finalizeReportBtn.innerHTML = '<i data-lucide="check-square"></i> Report Signed & Locked';
        } else {
            reportEditorTextarea.removeAttribute("disabled");
            finalizeReportBtn.removeAttribute("disabled");
            finalizeReportBtn.innerHTML = '<i data-lucide="lock"></i> Sign & Finalize Report';
        }
        lucide.createIcons();
    }

    // Live preview update on text modifications
    reportEditorTextarea.addEventListener("input", () => {
        const md = reportEditorTextarea.value;
        reportLivePreview.innerHTML = marked.parse(md);
        
        // Autosave report markdown overrides (debounce or direct update)
        autosaveReportDraft(md);
    });

    // Simple delay wrapper to avoid DB thrashing during typing
    let autosaveTimeout = null;
    function autosaveReportDraft(md) {
        clearTimeout(autosaveTimeout);
        autosaveTimeout = setTimeout(async () => {
            if (!activeCaseId) return;
            try {
                await fetch(`/api/cases/${activeCaseId}/report`, {
                    method: "PUT",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ report_markdown: md })
                });
            } catch (err) {
                console.error("Autosave draft failed:", err);
            }
        }, 800);
    }

    // Finalize clinical report
    finalizeReportBtn.addEventListener("click", async () => {
        if (!activeCaseId) return;

        const confirmed = confirm("Are you sure you want to sign off and lock this report? This will finalize the medical record and prevent further overrides.");
        if (!confirmed) return;

        finalizeReportBtn.setAttribute("disabled", "true");
        finalizeReportBtn.innerHTML = '<i class="animate-spin" data-lucide="loader-2"></i> Locking report...';
        lucide.createIcons();

        try {
            // First save any current changes in the editor
            await fetch(`/api/cases/${activeCaseId}/report`, {
                method: "PUT",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ report_markdown: reportEditorTextarea.value })
            });

            // POST to finalize
            const response = await fetch(`/api/cases/${activeCaseId}/finalize`, {
                method: "POST"
            });

            if (!response.ok) throw new Error("Could not finalize case record.");

            // Refresh details
            await loadCases();
            await selectCase(activeCaseId);

        } catch (error) {
            console.error("Finalize error:", error);
            alert(`Finalization failed:\n${error.message}`);
            finalizeReportBtn.removeAttribute("disabled");
            finalizeReportBtn.innerHTML = '<i data-lucide="lock"></i> Sign & Finalize Report';
            lucide.createIcons();
        }
    });

    // PDF Dossier Generation
    downloadPdfBtn.addEventListener("click", async () => {
        if (!activeCase) return;

        downloadPdfBtn.setAttribute("disabled", "true");
        const originalText = downloadPdfBtn.querySelector("span").innerText;
        downloadPdfBtn.querySelector("span").innerText = "Generating PDF...";

        try {
            // Copy live content to printer container
            const mdReport = reportEditorTextarea.value;
            reportPrintContainer.innerHTML = marked.parse(mdReport);

            // Append curated/kept WSI patches to the printable dossier if present
            const selectedPatches = activeCase.patches.filter(p => p.selected);
            if (selectedPatches.length > 0) {
                let patchesHtml = `
                    <hr style="margin-top: 30px; border-top: 2px solid #000;"/>
                    <h2 style="font-size: 14pt; font-weight: bold; margin-top: 20px; color: #000; font-family: sans-serif;">SELECTED PATHOLOGY HOTSPOTS (TISSUE ROIs)</h2>
                    <p style="font-size: 10pt; color: #555; margin-bottom: 15px;">The following ${selectedPatches.length} high-power field (HPF) patches were selected and verified by the pathologist for scoring.</p>
                    <div style="display: grid; grid-template-columns: repeat(2, 1fr); gap: 15px; margin-top: 15px;">
                `;
                
                selectedPatches.forEach((patch, idx) => {
                    patchesHtml += `
                        <div style="border: 1px solid #ccc; padding: 10px; text-align: center; background: #fafafa; border-radius: 5px; box-sizing: border-box; page-break-inside: avoid;">
                            <img src="${window.location.origin + patch.url}" style="width: 100%; max-width: 250px; height: auto; display: block; margin: 0 auto 8px; border-radius: 3px; border: 1px solid #ddd;"/>
                            <div style="font-size: 8.5pt; font-family: monospace; color: #333; font-weight: bold;">
                                ROI #${idx + 1} &mdash; Field ID: ${patch.filename}
                            </div>
                            <div style="font-size: 7.5pt; font-family: monospace; color: #666; margin-top: 2px;">
                                Coordinate: [x=${patch.x}, y=${patch.y}] | Region: ${patch.region}
                            </div>
                        </div>
                    `;
                });
                
                patchesHtml += `</div>`;
                reportPrintContainer.innerHTML += patchesHtml;
            }

            // Show printing container, wait for browser to paint, run html2pdf
            reportPrintContainer.style.display = "block";
            await new Promise(resolve => setTimeout(resolve, 250));

            const opt = {
                margin: 15,
                filename: `OncoGemma_Synoptic_Report_${activeCase.case.id}.pdf`,
                image: { type: 'jpeg', quality: 0.98 },
                html2canvas: { 
                    scale: 2, 
                    useCORS: true, 
                    logging: false,
                    scrollY: 0,
                    scrollX: 0
                },
                jsPDF: { unit: 'mm', format: 'a4', orientation: 'portrait' }
            };

            await html2pdf().set(opt).from(reportPrintContainer).save();

        } catch (error) {
            console.error("PDF generation failed:", error);
            alert("Browser print execution failed. Triggering default print dialog.");
            window.print();
        } finally {
            reportPrintContainer.style.display = "none";
            downloadPdfBtn.removeAttribute("disabled");
            downloadPdfBtn.querySelector("span").innerText = originalText;
        }
    });


    // --- HELPERS & INITIALIZATION ---

    function formatBytes(bytes, decimals = 2) {
        if (bytes === 0) return '0 Bytes';
        const k = 1024;
        const dm = decimals < 0 ? 0 : decimals;
        const sizes = ['Bytes', 'KB', 'MB', 'GB', 'TB'];
        const i = Math.floor(Math.log(bytes) / Math.log(k));
        return parseFloat((bytes / Math.pow(k, i)).toFixed(dm)) + ' ' + sizes[i];
    }

    function escapeHtml(unsafe) {
        return unsafe
             .replace(/&/g, "&amp;")
             .replace(/</g, "&lt;")
             .replace(/>/g, "&gt;")
             .replace(/"/g, "&quot;")
             .replace(/'/g, "&#039;");
    }

    // Startup call to fetch previous slide records
    loadCases();
});
