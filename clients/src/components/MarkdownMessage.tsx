import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

interface MarkdownMessageProps {
  text: string;
  compact?: boolean;
}

export function MarkdownMessage({ text, compact = false }: MarkdownMessageProps) {
  return (
    <div className={compact ? "markdown-content markdown-content-compact" : "markdown-content"}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          a: ({ children, ...props }) => (
            <a {...props} target="_blank" rel="noreferrer">
              {children}
            </a>
          ),
        }}
      >
        {text}
      </ReactMarkdown>
    </div>
  );
}
