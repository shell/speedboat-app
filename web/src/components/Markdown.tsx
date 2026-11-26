import { memo, useRef, type ComponentPropsWithoutRef } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import { useCopy } from "../hooks/useCopy";

function CodeBlock(props: ComponentPropsWithoutRef<"pre">) {
  const ref = useRef<HTMLPreElement>(null);
  const [state, copy] = useCopy();
  return (
    <div className="codeblock">
      <pre ref={ref} {...props} />
      <button
        type="button"
        className="btn btn-ghost btn-compact codeblock-copy"
        onClick={() => copy(ref.current?.textContent ?? "")}
      >
        {state === "copied" ? "Copied" : state === "failed" ? "Couldn't copy" : "Copy"}
      </button>
    </div>
  );
}

const components: Components = {
  pre: ({ node: _node, ...props }) => <CodeBlock {...props} />,
  a: ({ node: _node, ...props }) => <a {...props} target="_blank" rel="noreferrer noopener" />,
};

/** Model output as Markdown. Raw HTML is not rendered (react-markdown default). */
export const Markdown = memo(function Markdown({ content }: { content: string }) {
  return (
    <div className="md">
      <ReactMarkdown components={components}>{content}</ReactMarkdown>
    </div>
  );
});
