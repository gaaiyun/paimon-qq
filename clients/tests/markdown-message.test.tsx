import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { MarkdownMessage } from "../src/components/MarkdownMessage";

describe("MarkdownMessage", () => {
  it("renders headings, GFM tables, links, and code", () => {
    render(
      <MarkdownMessage
        text={[
          "## 派蒙报告",
          "",
          "| 项目 | 状态 |",
          "| --- | --- |",
          "| Hermes | 已连接 |",
          "",
          "- 支持 `Markdown`",
          "- 打开 [文档](https://example.com)",
        ].join("\n")}
      />,
    );

    expect(screen.getByRole("heading", { name: "派蒙报告" })).toBeTruthy();
    expect(screen.getByRole("table")).toBeTruthy();
    expect(screen.getByText("Markdown").tagName).toBe("CODE");
    expect(screen.getByRole("link", { name: "文档" }).getAttribute("target"))
      .toBe("_blank");
  });
});
