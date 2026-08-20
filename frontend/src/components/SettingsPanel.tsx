// 设置面板：模式切换（demo/Agent）+ DeepSeek/Embedding Key 输入 + 保存 + 测试连接。
// Key 用 password 输入，留空 = 不改动；保存后立即生效（无需刷新）。
// 无 Key 切 Agent 由后端拦截（400），前端给出 toast 提示。

import { useEffect, useState } from "react";
import { useSettingsStore } from "../store/settingsStore";
import { Card, Toast } from "./ui";

type Mode = "demo" | "agent";

export function SettingsPanel() {
  const { info, load, save, verify, saving, verifying, error, verifyResult } =
    useSettingsStore();

  const [mode, setMode] = useState<Mode>("demo");
  const [deepseekKey, setDeepseekKey] = useState("");
  const [embeddingKey, setEmbeddingKey] = useState("");
  const [toast, setToast] = useState<{ kind: "ok" | "err"; message: string } | null>(null);

  // 初始加载后同步当前模式
  useEffect(() => {
    void load();
  }, [load]);
  useEffect(() => {
    if (info) setMode(info.mode);
  }, [info]);

  // toast 自动消失（单最终态，避免 loading 闪烁）
  useEffect(() => {
    if (!toast) return;
    const t = setTimeout(() => setToast(null), 3000);
    return () => clearTimeout(t);
  }, [toast]);

  const flash = (kind: "ok" | "err", message: string) => setToast({ kind, message });

  const onSave = async () => {
    const ok = await save({
      mode,
      deepseek_key: deepseekKey || undefined,
      embedding_key: embeddingKey || undefined,
    });
    if (ok) {
      flash("ok", "设置已保存并立即生效");
      setDeepseekKey("");
      setEmbeddingKey("");
    } else {
      flash("err", error || "保存失败");
    }
  };

  const onVerify = async () => {
    const ok = await verify();
    if (!ok) {
      flash("err", error || "验证失败");
      return;
    }
    const r = useSettingsStore.getState().verifyResult;
    if (r) {
      flash(r.valid ? "ok" : "err", r.message);
    }
  };

  const llmReady = !!info?.llm_configured || !!deepseekKey;

  return (
    <div className="page">
      <div className="page-head">
        <h1>设置</h1>
      </div>

      <div className="detail-grid">
        <Card title="运行模式" icon="🧭">
          <div className="settings-form">
            <div className="field">
              <label>模式</label>
              <div className="segmented">
                <button
                  className={mode === "demo" ? "active" : ""}
                  onClick={() => setMode("demo")}
                >
                  Demo（mock）
                </button>
                <button
                  className={mode === "agent" ? "active" : ""}
                  onClick={() => setMode("agent")}
                >
                  Agent（真实）
                </button>
              </div>
              <div className="muted field-hint">
                demo = 内置假数据，零成本体验完整 UI；agent = 真实调用 LLM/搜索（需配置 Key）。
              </div>
            </div>

            <div className="field">
              <label>DeepSeek API Key</label>
              <input
                className="input"
                type="password"
                value={deepseekKey}
                placeholder={
                  info?.llm_configured ? "已配置，留空 = 不改动" : "粘贴 DeepSeek Key（sk-...）"
                }
                onChange={(e) => setDeepseekKey(e.target.value)}
                autoComplete="off"
              />
              <div className="muted field-hint">
                Key 持久化到 data 卷（settings 表），重启/容器重建不丢失。
              </div>
            </div>

            <div className="field">
              <label>Embedding API Key（可选）</label>
              <input
                className="input"
                type="password"
                value={embeddingKey}
                placeholder={
                  info?.embedding_configured
                    ? "已配置，留空 = 不改动"
                    : "OpenAI 兼容接口 Key（如硅基流动）"
                }
                onChange={(e) => setEmbeddingKey(e.target.value)}
                autoComplete="off"
              />
              <div className="muted field-hint">
                不配置则 embedding 走 mock（真实研究需配置以启用向量检索）。
              </div>
            </div>

            <div className="settings-actions">
              <button className="btn" onClick={onSave} disabled={saving}>
                {saving ? "保存中…" : "保存"}
              </button>
              <button
                className="btn btn-ghost"
                onClick={onVerify}
                disabled={verifying || !llmReady}
                title={!llmReady ? "请先配置 DeepSeek Key" : ""}
              >
                {verifying ? "测试中…" : "测试连接"}
              </button>
            </div>

            {mode === "agent" && !llmReady ? (
              <div className="settings-warn">
                ⚠ 切换到 Agent 模式需先配置 DeepSeek Key，否则无法进行真实研究。
              </div>
            ) : null}

            {verifyResult ? (
              <div className={`settings-verify ${verifyResult.valid ? "ok" : "err"}`}>
                {verifyResult.valid ? "✓ " : "✗ "}
                {verifyResult.message}
              </div>
            ) : null}
          </div>
        </Card>

        <Card title="当前状态" icon="ℹ️">
          <div className="settings-status">
            <div className="row-flex" style={{ justifyContent: "space-between" }}>
              <span>运行模式</span>
              <span className={`mode-badge ${info?.mode ?? "demo"}`}>
                {info?.mode === "agent" ? "Agent" : "Demo"}
              </span>
            </div>
            <div className="row-flex" style={{ justifyContent: "space-between" }}>
              <span>DeepSeek Key</span>
              <span className={info?.llm_configured ? "ok-text" : "muted"}>
                {info?.llm_configured ? "✓ 已配置" : "未配置"}
              </span>
            </div>
            <div className="row-flex" style={{ justifyContent: "space-between" }}>
              <span>Embedding Key</span>
              <span className={info?.embedding_configured ? "ok-text" : "muted"}>
                {info?.embedding_configured ? "✓ 已配置" : "未配置（mock）"}
              </span>
            </div>
            <div className="muted field-hint" style={{ marginTop: 12 }}>
              切换模式/保存 Key 后立即生效：新任务使用新配置；运行中任务不受影响（已持有旧 client）。
            </div>
          </div>
        </Card>
      </div>

      {toast ? <Toast kind={toast.kind} message={toast.message} /> : null}
    </div>
  );
}
