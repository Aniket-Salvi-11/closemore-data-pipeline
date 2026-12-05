import { act, fireEvent, render, renderHook, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api-service", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api-service")>();
  return { ...actual, askQuestion: vi.fn(), stopQuestion: vi.fn(), logDeletedQuestion: vi.fn() };
});

import { ChatComposer } from "@/components/chat/ChatComposer";
import { ChatMessageView } from "@/components/chat/ChatMessage";
import {
  askQuestion,
  logDeletedQuestion,
  QuestionStoppedError,
  stopQuestion,
} from "@/lib/api-service";
import { useChat } from "@/hooks/use-chat";

const ask = vi.mocked(askQuestion);
const stopOnServer = vi.mocked(stopQuestion);

/** An askQuestion that waits until it is stopped (like a slow answer). */
function slowAnswer() {
  ask.mockImplementationOnce(
    (_q, _s, options) =>
      new Promise((_resolve, reject) => {
        options?.signal?.addEventListener("abort", () => reject(new QuestionStoppedError()));
      }),
  );
}

describe("Stop button", () => {
  beforeEach(() => {
    window.sessionStorage.clear(); // the chat is saved per tab; each test starts with an empty one
    ask.mockReset();
    stopOnServer.mockReset();
  });

  it("stops at once, tells the server which question, and marks the question as stopped", async () => {
    slowAnswer();
    const { result } = renderHook(() => useChat());
    let pending: Promise<void> = Promise.resolve();
    act(() => {
      pending = result.current.send("which deals look risky");
    });
    expect(result.current.status).toBe("thinking");
    const sentId = ask.mock.calls[0]?.[2]?.clientRequestId;
    expect(sentId).toBeTruthy();

    await act(async () => {
      result.current.stop();
      await pending;
    });
    expect(result.current.status).toBe("idle");
    expect(stopOnServer).toHaveBeenCalledWith(sentId);
    // No reply: the question itself is marked as stopped.
    expect(result.current.messages.map((m) => [m.role, m.content, m.stopped ?? false])).toEqual([
      ["user", "which deals look risky", true],
    ]);
    expect(result.current.error).toBeNull(); // a stop is not an error
  });

  it("after a stop the next question works, and asking the same question again adds it anew", async () => {
    slowAnswer();
    ask.mockResolvedValueOnce({ answer: "Here are your contacts." });
    const { result } = renderHook(() => useChat());
    let pending: Promise<void> = Promise.resolve();
    act(() => {
      pending = result.current.send("which deals look risky");
    });
    await act(async () => {
      result.current.stop();
      await pending;
    });
    await act(async () => {
      await result.current.send("which deals look risky");
    });
    // The stopped question stays (marked); the same question asked again is a new, answered one.
    expect(result.current.messages.map((m) => [m.role, m.content, m.stopped ?? false])).toEqual([
      ["user", "which deals look risky", true],
      ["user", "which deals look risky", false],
      ["assistant", "Here are your contacts.", false],
    ]);
    expect(ask.mock.calls[1]?.[2]?.clientRequestId).not.toBe(
      ask.mock.calls[0]?.[2]?.clientRequestId,
    );
  });

  it("an answer that arrives after Stop is not shown", async () => {
    let finish: (v: { answer: string }) => void = () => {};
    ask.mockImplementationOnce(() => new Promise((resolve) => (finish = resolve)));
    const { result } = renderHook(() => useChat());
    let pending: Promise<void> = Promise.resolve();
    act(() => {
      pending = result.current.send("which deals look risky");
    });
    await act(async () => {
      result.current.stop();
      finish({ answer: "late answer" });
      await pending;
    });
    expect(result.current.messages.some((m) => m.content === "late answer")).toBe(false);
  });

  it("Clear while answering stops it without a marker", async () => {
    slowAnswer();
    const { result } = renderHook(() => useChat());
    let pending: Promise<void> = Promise.resolve();
    act(() => {
      pending = result.current.send("which deals look risky");
    });
    await act(async () => {
      result.current.clear();
      await pending;
    });
    expect(result.current.messages).toEqual([]);
    expect(stopOnServer).toHaveBeenCalledTimes(1);
  });

  it("the send button becomes Stop while answering", () => {
    const onStop = vi.fn();
    const { rerender } = render(
      <ChatComposer disabled={false} onSubmit={vi.fn()} onStop={onStop} />,
    );
    expect(screen.getByRole("button", { name: "Send question" })).toBeInTheDocument();
    rerender(<ChatComposer disabled onSubmit={vi.fn()} onStop={onStop} />);
    fireEvent.click(screen.getByRole("button", { name: "Stop answering" }));
    expect(onStop).toHaveBeenCalledTimes(1);
  });

  it("a stopped question has a delete button that removes only it", async () => {
    slowAnswer();
    ask.mockResolvedValueOnce({ answer: "Here are your contacts." });
    const { result } = renderHook(() => useChat());
    let pending: Promise<void> = Promise.resolve();
    act(() => {
      pending = result.current.send("which deals look risky");
    });
    await act(async () => {
      result.current.stop();
      await pending;
    });
    await act(async () => {
      await result.current.send("show my contacts");
    });
    const stopped = result.current.messages[0];
    const answered = result.current.messages[1];
    act(() => result.current.deleteStopped(answered?.id ?? "")); // not stopped: stays
    expect(result.current.messages).toHaveLength(3);
    act(() => result.current.deleteStopped(stopped?.id ?? ""));
    expect(vi.mocked(logDeletedQuestion)).toHaveBeenCalledWith(
      expect.objectContaining({
        clientRequestId: ask.mock.calls[0]?.[2]?.clientRequestId, // the same id the question was sent with
        question: "which deals look risky",
      }),
    );
    expect(result.current.messages.map((m) => m.content)).toEqual([
      "show my contacts",
      "Here are your contacts.",
    ]);

    const onDelete = vi.fn();
    const { rerender } = render(
      <ChatMessageView
        message={{ id: "q1", role: "user", content: "which deals", stopped: true }}
        onDelete={onDelete}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Delete this question" }));
    expect(onDelete).toHaveBeenCalledWith("q1");
    rerender(
      <ChatMessageView
        message={{ id: "q2", role: "user", content: "answered" }}
        onDelete={onDelete}
      />,
    );
    expect(screen.queryByRole("button", { name: "Delete this question" })).not.toBeInTheDocument();
  });

  it("an old 'Stopped' marker saved by an earlier version is not shown", () => {
    const { container } = render(
      <ChatMessageView
        message={{ id: "s", role: "assistant", content: "Stopped.", stopped: true }}
      />,
    );
    expect(container).toBeEmptyDOMElement();
  });
});
