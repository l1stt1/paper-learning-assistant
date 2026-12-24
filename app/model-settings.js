export function createModelSettingsManager({ api, getLibrary, onChange, toast }) {
  const $ = (id) => document.getElementById(id);
  const state = { pending: false, loaded: false, busy: false, options: {}, incompatible: false };
  const fields = {
    backend: "model-backend", base_url: "model-api-url", model: "model-api-name",
    key_env: "model-key-env", reasoning_effort: "model-reasoning",
  };
  const defaults = { backend: "codex", base_url: "https://api.openai.com/v1", model: "", key_env: "OPENAI_API_KEY", reasoning_effort: "" };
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
    $("model-settings-save").disabled = state.pending || !state.loaded || state.busy || (apiSelected && state.incompatible) || !getLibrary()?.token;
    $("model-settings-refresh").disabled = state.pending;
    $("model-settings-busy").hidden = !state.busy;
  }

  function updateParameters() {
    let official = false;
    try { official = new URL($("model-api-url").value).hostname === "api.openai.com"; } catch {}
    const profiles = state.options.profiles || {};
    const name = $("model-api-name").value.trim().toLowerCase();
    const profile = official && Object.hasOwn(profiles, name) ? profiles[name] : null;
    const effort = $("model-reasoning");
    for (const option of effort.options) {
      option.disabled = Boolean(option.value && profile && !profile.efforts.includes(option.value));
    }
    const mode = $("model-output-mode").value;
    const limit = $("model-output-limit");
    const ceiling = profile?.limit || 131072;
    $("model-output-manual").hidden = limit.disabled = mode !== "manual";
    limit.max = String(ceiling);
    let help = "服务默认会省略输出上限参数，实际限制由服务决定。推理和回答都计入输出。";
    if (mode === "auto") {
      const [brief, long] = state.options.auto[effort.value || "default"].map(n => count(Math.min(n, ceiling)));
      help = "每次提问、逐页阅读最多 " + brief + "，导读、概念、对照和跨文任务最多 " + long + " 个 token，均含推理。";
    } else if (mode === "manual") {
      help = "该上限对所有生成任务生效。上限过小可能截断回答，未用完的额度不会按上限计费。";
    }
    if (!profile && name) help += " 当前模型没有内置兼容信息，请核对服务支持的参数。";
    $("model-output-help").textContent = help;
    let problem = "";
    if (effort.value && profile && !profile.efforts.includes(effort.value)) {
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

  function sync(status = getLibrary()?.model_backend) {
    const label = status?.label || "当前选择的模型服务";
    document.querySelectorAll(".model-service-label").forEach((item) => { item.textContent = label; });
    if (!status) return;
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
      state.loaded = true;
      state.options = status.model_options;
      fill(status.settings); sync(status); onChange(status);
      message("已读取当前设置；没有发送模型请求。");
    } catch (error) { message(error.message, true); }
    finally { state.pending = false; updateControls(); }
  }

  async function save(event) {
    event.preventDefault();
    if (state.pending || state.busy || !state.loaded) return;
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
      message("设置已保存，下次主动生成时生效；没有发送模型请求。");
      toast("模型设置已保存，现有学习记录与问题草稿保留。");
    } catch (error) { message(error.message, true); }
    finally { state.pending = false; updateControls(); }
  }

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
  return { sync };
}
