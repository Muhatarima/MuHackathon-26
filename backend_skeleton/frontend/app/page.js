"use client";

import { useState } from "react";
import { apiFetch } from "@/lib/api";

export default function Home() {
  const [prompt, setPrompt] = useState("");
  const [answer, setAnswer] = useState("");
  const [error, setError] = useState("");

  async function askAI() {
    try {
      setAnswer("Thinking...");
      const data = await apiFetch("/ai/ask", {
        method: "POST",
        body: JSON.stringify({ prompt }),
      });
      setAnswer(data.response);
    } catch (e) {
      setAnswer("");
      setError(e.message);
    }
  }

  return (
    <main className="p-8 max-w-xl mx-auto space-y-6">
      {error && <p className="text-red-600">{error}</p>}

      <section className="space-y-2">
        <h2 className="font-bold">Ask AI</h2>
        <input
          className="border p-2 w-full"
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          placeholder="Ask something"
        />
        <button className="border px-4" onClick={askAI}>Ask</button>
        <p>{answer}</p>
      </section>
    </main>
  );
}
