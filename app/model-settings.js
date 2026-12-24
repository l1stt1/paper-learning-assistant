export function parameterLabel(parameters) {
  const effort = parameters.reasoning_effort || "服务默认";
  const limit = parameters.max_output_tokens;
  return `推理 ${effort} · ${limit == null ? "输出上限由服务决定" : "上限 " + limit.toLocaleString("zh-CN") + " token"}`;
}

export function createModelSettingsManager({ api, getLibrary, onChange, toast }) {
  const $ = (id) => document.getElementById(id);
  const state = { pending: false, loaded: false, busy: false, options: {}, incompatible: false, stale: false };
  const fields = {
    backend: "model-backend", base_url: "model-api-url", model: "model-api-name",
    key_env: "model-key-env", reasoning_effort: "model-reasoning",
  };
  const defaults = { backend: "codex", base_url: "https://api.openai.com/v1", model: "", key_env: "OPENAI_API_KEY", reasoning_effort: "auto", max_output_tokens: "auto" };
  const count = (value) => Number.isSafeInteger(value) && value >= 0 ? value.toLocaleString("zh-CN") : "未记录";

  function message(value, error = false) {
    $("model-settings-message").textContent = value;
    $("model-settings-message").hidden = !value;
    $("model-settings-message").classList.toggle("is-error", error);
  }

  function updateControls() {
    const apiSelected = $("model-backend").value === "openai";
    $("model-api-fields").hidden = !apiSelected;
    $("model-api-fields").disabled = !apiSelected;
    $("model-cli-note").hidden = apiSelected;
    $("model-settings-fields").disabled = state.pending || !state.loaded;
    $("model-settings-save").disabled = state.pending || !state.loaded || state.stale || state.busy || (apiSelected && state.incompatible) || !getLibrary()?.token;
    $("model-settings-refresh").disabled = state.pending;
    $("model-settings-busy").hidden = !state.busy;
  }

  function renderPreview(profile, effort, mode, limit) {
    const table = $("model-preview");
    const { routes, auto } = state.options;
    table.hidden = !routes || (mode !== "auto" && effort !== "auto");
    if (table.hidden) return;
    const body = $("model-preview-body");
    body.replaceChildren();
    for (const [kind, label] of [
      ["question", "通俗、标准提问与逐页阅读"], ["question_deep", "深入提问"],
      ["study", "单篇导读、概念与逐项对照"], ["comparison", "跨文问答、关系与总结"],
    ]) {
      const [preferred, column] = routes[kind];
      const applied = effort === "auto" ? (profile?.efforts.includes(preferred) ? preferred : "") : effort;
      let ceiling = "服务默认";
      if (mode === "auto" && (profile || effort !== "auto")) {
        ceiling = count(Math.min(auto[applied || "default"][column], profile?.limit ?? Infinity));
      } else if (mode === "manual") ceiling = limit.validity.valid ? count(limit.valueAsNumber) : "待调整";
      const row = body.insertRow();
      const heading = document.createElement("th");
      heading.scope = "row"; heading.textContent = label; row.append(heading);
      row.insertCell().textContent = applied || "服务默认";
      row.insertCell().textContent = ceiling;
    }
  }

  function updateParameters() {
    let official = false;
    try { official = new URL($("model-api-url").value).hostname === "api.openai.com"; } catch {}
    const profiles = state.options.profiles || {};
    const name = $("model-api-name").value.trim().toLowerCase();
    const profile = official && Object.hasOwn(profiles, name) ? profiles[name] : null;
    const effort = $("model-reasoning");
    for (const option of effort.options) {
      option.disabled = Boolean(option.value && option.value !== "auto" && profile && !profile.efforts.includes(option.value));
    }
    const mode = $("model-output-mode").value;
    const limit = $("model-output-limit");
    const ceiling = profile?.limit || 131072;
    $("model-output-manual").hidden = limit.disabled = mode !== "manual";
    limit.max = String(ceiling);
    renderPreview(profile, effort.value, mode, limit);
    let help = "输出上限由服务决定。";
    if (mode === "auto") {
      help = "输出上限随任务和推理强度调整。";
    } else if (mode === "manual") {
      help = "所有任务共用手动上限，过小可能截断结果。";
    }
    if (!profile && name) {
      help = effort.value === "auto"
        ? "当前服务或模型没有内置兼容信息，自动推理使用服务默认值。" + (mode === "auto" ? "输出上限也由服务决定。" : help)
        : help + " 当前模型没有内置兼容信息，请核对服务支持的参数。";
    } else if (profile && !profile.efforts.length && effort.value === "auto") {
      help = "该模型不支持指定推理强度，自动模式会省略此参数。" + help;
    }
    $("model-output-help").textContent = help + " 上限按 token 计，包含推理和回答。";
    let problem = "";
    if (effort.value && effort.value !== "auto" && profile && !profile.efforts.includes(effort.value)) {
      problem = "当前模型不支持 " + effort.value + "，请选择其他推理强度或使用服务默认值。";
    } else if (mode === "manual" && !limit.validity.valid) {
      problem = "请输入 256 到 " + count(ceiling) + " 之间的整数，或更换输出方式。";
    }
    state.incompatible = Boolean(problem);
    $("model-compatibility").textContent = problem;
    $("model-compatibility").hidden = !problem;
    if (problem) $("model-compatibility").closest("details").open = true;
    updateControls();
  }

  function updateProvider() {
    const names = $("model-names");
    names.replaceChildren();
    try {
      if (new URL($("model-api-url").value).hostname === "api.openai.com") {
        for (const name of Object.keys(state.options.profiles || {})) names.append(new Option(name, name));
      }
    } catch {}
    updateParameters();
  }

  function previewCalls(status = getLibrary()?.model_backend) {
    const params = status?.request_parameters;
    const question = $("question-depth").value === "deep" ? "question_deep" : "question";
    for (const [id, kind] of [["question-parameters", question], ["comparison-parameters", "comparison"]]) {
      $(id).hidden = !params?.[kind];
      $(id).textContent = params?.[kind] ? parameterLabel(params[kind]) : "";
    }
    const study = $("study-parameters");
    study.hidden = !params?.study;
    if (!study.hidden) {
      const rows = [["逐页阅读", "study_pages"], ["单篇整理", "study"]];
      if ($("study-cross-enable").checked) rows.push(["跨文整理", "study_cross"]);
      study.textContent = rows.map(([name, key]) => name + " · " + parameterLabel(params[key])).join("　");
    }
  }

  function sync(status = getLibrary()?.model_backend) {
    const label = status?.label || "当前选择的模型服务";
    document.querySelectorAll(".model-service-label").forEach((item) => { item.textContent = label; });
    if (!status) return;
    previewCalls(status);
    state.busy = Boolean(status.busy);
    $("model-settings-current").textContent = `当前使用：${label}`;
    $("model-settings-availability").textContent = status.message || (status.available ? "本机配置可用。" : "尚未配置可用的模型服务。");
    $("model-settings-availability").classList.toggle("is-error", !status.available);
    const usage = status.usage || {};
    $("model-usage-calls").textContent = count(usage.calls);
    $("model-usage-api-calls").textContent = count(usage.api_calls);
    ["input", "output", "total"].forEach((key) => {
      $("model-usage-" + key).textContent = usage.token_usage_calls > 0 ? count(usage[key + "_tokens"]) : "未提供";
    });
    $("model-usage-warning").textContent = usage.warning || "";
    $("model-usage-warning").hidden = !usage.warning;
    updateControls();
  }

  function fill(settings) {
    Object.entries(fields).forEach(([key, id]) => { $(id).value = settings?.[key] ?? defaults[key]; });
    const limit = settings?.max_output_tokens;
    $("model-output-mode").value = Number.isInteger(limit) ? "manual" : limit === "auto" ? "auto" : "default";
    $("model-output-limit").value = Number.isInteger(limit) ? limit : 16384;
    updateProvider();
  }

  async function refresh() {
    if (state.pending) return;
    state.pending = true; updateControls(); message("正在读取本机模型设置…");
    try {
      const status = await api("/api/model-settings");
      state.loaded = true; state.stale = false;
      state.options = status.model_options;
      fill(status.settings); sync(status); onChange(status);
      message("已读取当前设置；没有发送模型请求。");
    } catch (error) { message(error.message, true); }
    finally { state.pending = false; updateControls(); }
  }

  async function save(event) {
    event.preventDefault();
    if (state.pending || state.stale || state.busy || !state.loaded) return;
    updateParameters();
    const settings = { backend: $("model-backend").value };
    if (settings.backend === "openai") {
      if (state.incompatible) return;
      Object.entries(fields).forEach(([key, id]) => { settings[key] = $(id).value.trim(); });
      const mode = $("model-output-mode").value;
      settings.max_output_tokens = mode === "manual" ? Number($("model-output-limit").value) : mode === "auto" ? "auto" : null;
    }
    state.pending = true; updateControls(); message("正在保存模型设置…");
    try {
      const status = await api("/api/model-settings", settings);
      fill(status.settings); sync(status); onChange(status);
      channel?.postMessage("changed");
      message("设置已保存，下次主动生成时生效；没有发送模型请求。");
      toast("模型设置已保存，现有学习记录与问题草稿保留。");
    } catch (error) { message(error.message, true); }
    finally { state.pending = false; updateControls(); }
  }

  const channel = typeof BroadcastChannel === "function" ? new BroadcastChannel("reader-model-settings") : null;
  channel?.addEventListener("message", async () => {
    try {
      const status = await api("/api/model-settings");
      if (JSON.stringify(status.settings) === JSON.stringify(getLibrary()?.model_backend?.settings)) return;
      if ($("model-settings-dialog").open) {
        state.stale = true;
        message("其他网页已更改模型设置。请重新读取状态后再编辑。", true);
      }
      onChange(status);
    } catch (error) { toast(error.message, true); }
  });
  $("question-depth").addEventListener("change", () => previewCalls());
  $("study-cross-enable").addEventListener("change", () => previewCalls());
  $("study-dialog").addEventListener("toggle", () => previewCalls());
  $("model-settings-open").addEventListener("click", () => {
    $("model-settings-dialog").showModal();
    refresh();
  });
  $("model-settings-close").addEventListener("click", () => $("model-settings-dialog").close());
  $("model-backend").addEventListener("change", updateControls);
  $("model-api-url").addEventListener("input", updateProvider);
  for (const id of ["model-api-name", "model-reasoning", "model-output-mode", "model-output-limit"]) {
    $(id).addEventListener("input", updateParameters);
  }
  $("model-settings-refresh").addEventListener("click", refresh);
  $("model-settings-form").addEventListener("submit", save);
  fill(defaults); updateControls();
  return { sync, previewCalls };
}
