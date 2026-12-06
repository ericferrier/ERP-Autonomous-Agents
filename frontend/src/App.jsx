import AgentConsole from "./AgentConsole.jsx";
import HealthCard from "./HealthCard.jsx";

export default function App() {
  return (
    <main className="page">
      <header className="header">
        <p className="eyebrow">AGENTIC ERP · PURCHASE-TO-PAY</p>
        <h1>P2P agent console</h1>
        <p className="intro">
          Describe what you need. The Planner proposes steps, you approve them, the Executor runs
          them through the P2P API, and the Error agent explains any failure.
        </p>
      </header>
      <HealthCard />
      <AgentConsole />
    </main>
  );
}
