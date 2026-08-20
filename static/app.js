const dropZone = document.getElementById("dropZone");
const fileInput = document.getElementById("fileInput");
const statusEl = document.getElementById("status");
const resultsEl = document.getElementById("results");
const resultsMeta = document.getElementById("resultsMeta");
const assetGrid = document.getElementById("assetGrid");
const downloadZipBtn = document.getElementById("downloadZipBtn");
const copyPromptBtn = document.getElementById("copyPromptBtn");
const generatorPrompt = document.getElementById("generatorPrompt");

const sliders = [
  ["whiteThreshold", "whiteThresholdVal"],
  ["closingRadius", "closingRadiusVal"],
  ["minAreaPercent", "minAreaPercentVal"],
  ["padding", "paddingVal"],
];

let sessionId = null;

sliders.forEach(([inputId, labelId]) => {
  const input = document.getElementById(inputId);
  const label = document.getElementById(labelId);
  const update = () => {
    label.textContent = input.value;
  };
  input.addEventListener("input", update);
  update();
});

copyPromptBtn.addEventListener("click", async () => {
  await navigator.clipboard.writeText(generatorPrompt.value);
  copyPromptBtn.textContent = "Copied!";
  setTimeout(() => {
    copyPromptBtn.textContent = "Copy prompt";
  }, 1500);
});

dropZone.addEventListener("click", () => fileInput.click());

dropZone.addEventListener("dragover", (e) => {
  e.preventDefault();
  dropZone.classList.add("dragover");
});

dropZone.addEventListener("dragleave", () => {
  dropZone.classList.remove("dragover");
});

dropZone.addEventListener("drop", (e) => {
  e.preventDefault();
  dropZone.classList.remove("dragover");
  const file = e.dataTransfer.files[0];
  if (file) processFile(file);
});

fileInput.addEventListener("change", () => {
  const file = fileInput.files[0];
  if (file) processFile(file);
});

downloadZipBtn.addEventListener("click", () => {
  if (!sessionId) return;
  window.location.href = `/download.zip?session_id=${encodeURIComponent(sessionId)}`;
});

function setStatus(message, type) {
  statusEl.innerHTML = message;
  statusEl.className = `status ${type}`;
  statusEl.classList.remove("hidden");
}

async function processFile(file) {
  resultsEl.classList.add("hidden");
  assetGrid.innerHTML = "";
  sessionId = null;

  setStatus("Extracting assets…", "loading");

  const formData = new FormData();
  formData.append("image", file);
  formData.append("white_threshold", document.getElementById("whiteThreshold").value);
  formData.append("closing_radius", document.getElementById("closingRadius").value);
  formData.append("min_area_percent", document.getElementById("minAreaPercent").value);
  formData.append("padding", document.getElementById("padding").value);

  try {
    const response = await fetch("/extract", {
      method: "POST",
      body: formData,
    });

    const data = await response.json();
    if (!response.ok) {
      throw new Error(data.error || "Extraction failed.");
    }

    sessionId = data.session_id;
    renderResults(data);
    const warnHtml = (data.warnings || [])
      .map((w) => `<li>${w}</li>`)
      .join("");
    if (warnHtml) {
      setStatus(
        `Found ${data.count} asset${data.count === 1 ? "" : "s"}.<ul>${warnHtml}</ul>`,
        "warning"
      );
    } else {
      setStatus(`Found ${data.count} asset${data.count === 1 ? "" : "s"}.`, "success");
    }
  } catch (err) {
    setStatus(err.message, "error");
  }
}

function renderResults(data) {
  resultsMeta.textContent = `${data.count} assets detected via ${data.detection_method.replace("_", " ")} · source ${data.source_size.width}×${data.source_size.height}px`;

  assetGrid.innerHTML = data.assets
    .map(
      (asset) => `
      <article class="asset-card">
        <div class="asset-preview">
          <img src="${asset.preview}" alt="${asset.filename}">
        </div>
        <div class="asset-meta">
          <p>${asset.filename} · ${asset.size.width}×${asset.size.height}px</p>
          <button type="button" class="btn btn-secondary btn-small" data-index="${asset.index}">
            Download
          </button>
        </div>
      </article>
    `
    )
    .join("");

  assetGrid.querySelectorAll("button[data-index]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const index = btn.getAttribute("data-index");
      window.location.href = `/download/${index}?session_id=${encodeURIComponent(sessionId)}`;
    });
  });

  resultsEl.classList.remove("hidden");
}
