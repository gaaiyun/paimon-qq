import type { IndependentConversation } from "../services/hermes/client";

interface SessionManagerProps {
  open: boolean;
  currentScope: "canonical" | "private";
  activeSessionId: string;
  selectedConversationId: string;
  canonicalModelLabel: string;
  conversations: IndependentConversation[];
  loading: boolean;
  switching: boolean;
  status: string;
  onClose: () => void;
  onReturnCanonical: () => void;
  onCreate: () => void;
  onSelect: (conversationId: string) => void;
  onRename: (conversationId: string) => void;
  onDelete: (conversationId: string) => void;
  onExport: (conversationId: string) => void;
  onImport: (file: File) => void;
}

function updatedLabel(updatedAt?: number): string {
  if (!updatedAt) return "更新时间未知";
  return `更新于 ${new Date(updatedAt * 1_000).toLocaleString()}`;
}

export function SessionManager({
  open,
  currentScope,
  activeSessionId,
  selectedConversationId,
  canonicalModelLabel,
  conversations,
  loading,
  switching,
  status,
  onClose,
  onReturnCanonical,
  onCreate,
  onSelect,
  onRename,
  onDelete,
  onExport,
  onImport,
}: SessionManagerProps) {
  if (!open) return null;

  const confirmDelete = (conversation: IndependentConversation) => {
    if (!window.confirm(`确认永久删除“${conversation.title}”吗？服务器记录会被物理删除。`)) return;
    onDelete(conversation.id);
  };

  return (
    <div
      className="session-manager-backdrop"
      onClick={(event) => {
        if (!switching && event.target === event.currentTarget) onClose();
      }}
    >
      <aside
        className="session-manager-drawer"
        role="dialog"
        aria-modal="true"
        aria-labelledby="session-manager-title"
      >
        <div className="session-manager-heading">
          <div>
            <h2 id="session-manager-title">会话管理</h2>
            <p>设备隔离，不接入 Hermes 记忆或工具</p>
          </div>
          <button
            type="button"
            className="session-manager-close"
            onClick={onClose}
            disabled={switching}
            aria-label="关闭会话管理"
          >
            ×
          </button>
        </div>

        <section className={`session-card ${currentScope === "canonical" ? "current" : ""}`}>
          <div className="session-card-heading">
            <div>
              <h3>共享主对话</h3>
              <p>多端共享的 Hermes 对话、记忆与工具</p>
            </div>
            {currentScope === "canonical" && <span className="session-current-badge">当前</span>}
          </div>
          <div className="session-card-model">
            <span>模型</span>
            <strong>{canonicalModelLabel}</strong>
          </div>
          {currentScope === "canonical" ? (
            <button type="button" disabled>当前对话</button>
          ) : (
            <button type="button" onClick={onReturnCanonical} disabled={switching}>
              回到共享主对话
            </button>
          )}
        </section>

        <div className="session-manager-toolbar">
          <button type="button" onClick={onCreate} disabled={switching}>新建独立对话</button>
          <label className={switching ? "disabled" : ""}>
            导入加密会话
            <input
              type="file"
              accept=".json,.paimon-private.json,application/json"
              aria-label="导入加密私密会话"
              disabled={switching}
              onChange={(event) => {
                const file = event.currentTarget.files?.[0];
                event.currentTarget.value = "";
                if (file) onImport(file);
              }}
            />
          </label>
        </div>

        {loading && <p className="session-manager-empty">正在读取设备私密会话…</p>}
        {!loading && conversations.length === 0 && (
          <p className="session-manager-empty">这台设备还没有独立对话。</p>
        )}

        {conversations.map((conversation) => {
          const isCurrent = currentScope === "private" && activeSessionId === conversation.id;
          const isSelected = selectedConversationId === conversation.id;
          return (
            <article
              key={conversation.id}
              aria-label={conversation.title}
              className={`session-card private ${isCurrent ? "current" : ""} ${isSelected ? "selected" : ""}`}
            >
              <div className="session-card-heading">
                <div>
                  <h3>{conversation.title}</h3>
                  <p>{updatedLabel(conversation.updated_at)}</p>
                </div>
                <div className="session-card-badges">
                  {isSelected && <span className="session-current-badge">已选择</span>}
                  {isCurrent && <span className="session-current-badge">当前</span>}
                </div>
              </div>
              <div className="session-card-model">
                <span>模型</span>
                <strong>{conversation.model || "服务器默认模型"}</strong>
              </div>
              <div className="session-card-actions">
                {isCurrent ? (
                  <button type="button" disabled>当前对话</button>
                ) : (
                  <button
                    type="button"
                    onClick={() => onSelect(conversation.id)}
                    disabled={switching}
                    aria-label={`继续${conversation.title}`}
                  >
                    继续
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => onRename(conversation.id)}
                  disabled={switching}
                  aria-label={`重命名${conversation.title}`}
                >
                  重命名
                </button>
                <button
                  type="button"
                  onClick={() => onExport(conversation.id)}
                  disabled={switching}
                  aria-label={`导出${conversation.title}`}
                >
                  导出
                </button>
                <button
                  type="button"
                  className="danger"
                  onClick={() => confirmDelete(conversation)}
                  disabled={switching}
                  aria-label={`删除${conversation.title}`}
                >
                  删除
                </button>
              </div>
            </article>
          );
        })}

        {status && (
          <div className={`session-manager-status ${switching ? "switching" : ""}`} role="status">
            {status}
          </div>
        )}
      </aside>
    </div>
  );
}
