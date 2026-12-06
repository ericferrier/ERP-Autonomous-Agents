import { useCallback, useEffect, useState } from "react";
import { requestJson } from "./api.js";

const serviceNames = {
  redis: "Redis",
  sqlite: "SQLite",
  chroma: "Chroma",
};

export default function HealthCard() {
  const [health, setHealth] = useState(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  const checkHealth = useCallback(async (signal) => {
    setLoading(true);
    setError("");
    try {
      setHealth(await requestJson("/api/health", { signal }));
    } catch (requestError) {
      if (requestError.name !== "AbortError") {
        setError(requestError.message || "Unable to reach the API.");
        setHealth(null);
      }
    } finally {
      if (!signal?.aborted) {
        setLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    checkHealth(controller.signal);
    return () => controller.abort();
  }, [checkHealth]);

  return (
    <section className="card health">
      <div className="health-row">
        <span className="eyebrow">SERVICES</span>
        {health &&
          Object.entries(health.dependencies).map(([name, status]) => (
            <span className="pill ok" key={name}>
              {serviceNames[name] ?? name}: {status}
            </span>
          ))}
        <button className="secondary small" onClick={() => checkHealth()} disabled={loading}>
          {loading ? "Checking..." : "Recheck"}
        </button>
      </div>
      {error && (
        <div className="message error" role="alert">
          API check failed: {error}
        </div>
      )}
    </section>
  );
}
