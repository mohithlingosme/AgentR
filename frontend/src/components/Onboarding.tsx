/**
 * The empty-state screen §14 asks for: what the platform does, how verification works here, what it costs.
 *
 * Shared by the projects page and the dashboard, so it lives with the other cross-page pieces rather than
 * inside one page module that the other then has to import.
 */
import { LinkButton, Panel } from "@/components/ui";

export function Onboarding() {
  const steps = [
    ["describe the question", "a brief, a jurisdiction, a budget ceiling"],
    ["approve the protocol", "the platform proposes it; only a person accepts it"],
    ["gather and read", "free sources by default, full text kept locally"],
    ["build the ledger", "every claim carries its support and locator"],
    ["draft and critique", "assembly, simulated peer review, integrity checks"],
    ["choose a venue", "legitimacy and fit recorded separately, with the date of each check"],
  ];
  return (
    <div className="space-y-4">
      <Panel
        title="Nothing is on this machine yet"
        subtitle="LexResearch AI runs a legal-research project end to end on one computer. It reads free sources, keeps everything in a local SQLite file, and parks at each gate where only a person may decide."
      >
        <ol className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          {steps.map(([title, detail], index) => (
            <li key={title} className="flex gap-2 text-[13px]">
              <span className="label-caps mt-0.5 tabular-nums">{index + 1}</span>
              <span>
                <span className="block">{title}</span>
                <span className="block text-[12px] text-ink-soft">{detail}</span>
              </span>
            </li>
          ))}
        </ol>
        <div className="mt-4 flex flex-wrap items-center gap-2">
          <LinkButton to="/projects/new" tone="primary">
            start a research project
          </LinkButton>
          <span className="text-[12px] text-ink-faint">
            or seed the labelled sample project to see the same workflow with clearly marked demo content
          </span>
        </div>
      </Panel>
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <Panel title="Twelve agents" subtitle="A research director and eleven specialists, each owning part of the pipeline.">
          <p className="text-[12.5px] text-ink-soft">
            Most of the work is deterministic Python: counting, ranking, matching, formatting. A local
            model is consulted only where phrasing genuinely needs it, and every model output is stored
            with the name of the backend that produced it. The agent monitor shows which was which, per
            call.
          </p>
        </Panel>
        <Panel title="Verification is a human act" subtitle="Nothing in the database becomes verified because a model said so.">
          <p className="text-[12.5px] text-ink-soft">
            Sources, authorities and claims each carry their own state. A machine may propose; only a
            named person may mark something verified, promote a topic, accept a thesis, choose a journal,
            or record that a submission was actually made.
          </p>
        </Panel>
        <Panel title="Money" subtitle="INR 200 per project by default, INR 0 for paid APIs.">
          <p className="text-[12.5px] text-ink-soft">
            A chargeable request is refused while the paid-API switch is off, and each one still needs an
            approval a person signed. The platform cannot submit a manuscript or pay a fee, and it records
            expenditure only when a human declares it or a call was genuinely made.
          </p>
        </Panel>
      </div>
    </div>
  );
}
