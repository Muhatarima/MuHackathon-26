"use client";

import { useState, useEffect } from "react";
import { useAuth } from "@clerk/nextjs";
import { apiFetch } from "@/lib/api";

export default function Home() {
  const { getToken, isSignedIn } = useAuth();
  const [items, setItems] = useState([]);
  const [title, setTitle] = useState("");
  const [prompt, setPrompt] = useState("");
  const [answer, setAnswer] = useState("");
  const [error, setError] = useState("");

  async function loadItems() {
    try {
      const token = await getToken();
      setItems(await apiFetch("/items/", token));
    } catch (e) {
      setError(e.message);
    }
  }

  async function addItem() {
    try {
      const token = await getToken();
      await apiFetch("/items/", token, {
        method: "POST",
        body: JSON.stringify({ title }),
      });
      setTitle("");
      loadItems();
    } catch (e) {
      setError(e.message);
    }
  }

  async function askAI() {
    try {
      setAnswer("Thinking...");
      const token = await getToken();
      const data = await apiFetch("/ai/ask", token, {
        method: "POST",
        body: JSON.stringify({ prompt }),
      });
      setAnswer(data.response);
    } catch (e) {
      setAnswer("");
      setError(e.message);
    }
  }

  useEffect(() => {
    if (isSignedIn) loadItems();
  }, [isSignedIn]);

  if (!isSignedIn) return <p className="p-8">Please sign in first.</p>;

  return (
    <main className="p-8 max-w-xl mx-auto space-y-6">
      {error && <p className="text-red-600">{error}</p>}

      <section className="space-y-2">
        <h2 className="font-bold">Items</h2>
        <div className="flex gap-2">
          <input
            className="border p-2 flex-1"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="New item title"
          />
          <button className="border px-4" onClick={addItem}>Add</button>
        </div>
        <ul className="list-disc pl-6">
          {items.map((i) => (
            <li key={i.id}>{i.title}</li>
          ))}
        </ul>
      </section>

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