/**
 * Portfolio and opportunity tracking: verified records and strictly typed value estimates.
 *
 * Items start PENDING_VERIFICATION and only a named human can verify one. Value types stay
 * distinct — realised totals count only ACTUAL and CONFIRMED amounts; the rest is pipeline.
 */
import { useState } from "react";

import { api } from "@/api/client";
import {
  AutoTable,
  Button,
  ErrorState,
  Loading,
  Panel,
  TextField,
} from "@/components/ui";
import { useApi } from "@/hooks/useApi";
import { ActionFeedback, PageHeading, actorName, firstRows, useAction } from "@/pages/growthShared";

const VALUE_TYPES = "ACTUAL, CONFIRMED, PENDING, ESTIMATED, HYPOTHETICAL";
const ITEM_TYPES = "RESEARCH_RECORD, PUBLICATION, GRANT, FELLOWSHIP, CONSULTANCY, AWARD, OTHER";

export function PortfolioPage() {
  const portfolio = useApi<Record<string, unknown>>(() => api.growth.portfolio(), []);
  const items = useApi<Record<string, unknown>>(() => api.growth.portfolioItems(), []);
  const summary = useApi<Record<string, unknown>>(() => api.growth.valueSummary(), []);
  const estimates = useApi<Record<string, unknown>>(() => api.growth.valueEstimates(), []);

  const addItem = useAction();
  const verifyItem = useAction();
  const addValue = useAction();

  const [title, setTitle] = useState("");
  const [itemType, setItemType] = useState("RESEARCH_RECORD");
  const [itemId, setItemId] = useState("");
  const [verificationRef, setVerificationRef] = useState("");
  const [label, setLabel] = useState("");
  const [amount, setAmount] = useState("");
  const [estimateType, setEstimateType] = useState("ESTIMATED");
  const [basis, setBasis] = useState("");
  const [sourceRef, setSourceRef] = useState("");

  const refresh = () => {
    portfolio.reload();
    items.reload();
    summary.reload();
    estimates.reload();
  };

  const submitItem = async () => {
    const value = await addItem.run(() =>
      api.growth.addPortfolioItem({
        actor: actorName(),
        title,
        item_type: itemType.trim().toUpperCase(),
      }),
    );
    if (value) {
      const created = (value as Record<string, unknown>).item as Record<string, unknown> | undefined;
      if (created?.id !== undefined) setItemId(String(created.id));
      setTitle("");
      refresh();
    }
  };

  const submitVerify = async () => {
    const value = await verifyItem.run(() =>
      api.growth.verifyPortfolioItem(itemId.trim(), {
        actor: actorName(),
        verification_ref: verificationRef,
      }),
    );
    if (value) {
      setVerificationRef("");
      refresh();
    }
  };

  const submitValue = async () => {
    const value = await addValue.run(() =>
      api.growth.addValueEstimate({
        actor: actorName(),
        label,
        amount_inr: Number(amount) || 0,
        estimate_type: estimateType.trim().toUpperCase(),
        basis,
        source_ref: sourceRef,
      }),
    );
    if (value) {
      setLabel("");
      setAmount("");
      setBasis("");
      setSourceRef("");
      refresh();
    }
  };

  const portfolioRows = firstRows(portfolio.data, "portfolios", "items");
  const itemRows = firstRows(items.data, "items", "portfolio_items");
  const estimateRows = firstRows(estimates.data, "value_estimates", "estimates", "items");
  const summaryRow = summary.data ? [summary.data as Record<string, unknown>] : [];
  const summaryRecord = summary.data ?? {};

  return (
    <div className="space-y-5">
      <PageHeading
        eyebrow="Opportunities"
        title="Portfolio and opportunity tracking"
        lede="Only records a person has verified are counted as verified research. Value types are kept apart: realised totals come from ACTUAL and CONFIRMED amounts only."
        actions={<Button onClick={refresh}>refresh</Button>}
      />

      <div className="grid gap-4 xl:grid-cols-3">
        <Panel title="Value summary" subtitle="Realised, pipeline and hypothetical amounts by type.">
          {summary.error && <ErrorState error={summary.error} retry={summary.reload} />}
          {summary.data && (
            <div className="space-y-3">
              <div className="grid grid-cols-2 gap-3">
                <div className="surface px-3 py-2">
                  <div className="label-caps">realised (INR)</div>
                  <div className="mt-1 font-display text-[22px] tabular-nums">{String(summaryRecord.realised_inr ?? "0")}</div>
                </div>
                <div className="surface px-3 py-2">
                  <div className="label-caps">pipeline (INR)</div>
                  <div className="mt-1 font-display text-[22px] tabular-nums">{String(summaryRecord.pipeline_inr ?? "0")}</div>
                </div>
              </div>
              <AutoTable rows={summaryRow} maxColumns={6} />
            </div>
          )}
        </Panel>

        <Panel title="Add a portfolio item" subtitle="A new item starts PENDING_VERIFICATION; only a named human can verify it with a reference.">
          <div className="space-y-3">
            <TextField label="title" value={title} onChange={setTitle} placeholder="Paper on deepfake liability" />
            <TextField label="item type" value={itemType} onChange={setItemType} hint={ITEM_TYPES} />
            <Button onClick={submitItem} disabled={addItem.busy || !title.trim()}>
              add item
            </Button>
            <ActionFeedback action={addItem} max={1000} />
          </div>
        </Panel>

        <Panel title="Verify an item" subtitle="Needs a verification reference (DOI, award letter, etc.). A machine actor is refused with 403.">
          <div className="space-y-3">
            <TextField label="item id" value={itemId} onChange={setItemId} placeholder="1" />
            <TextField label="verification reference" value={verificationRef} onChange={setVerificationRef} placeholder="doi:10.1000/xyz" />
            <Button tone="primary" onClick={submitVerify} disabled={verifyItem.busy || !itemId.trim() || !verificationRef.trim()}>
              verify item (human)
            </Button>
            <ActionFeedback action={verifyItem} max={1000} />
          </div>
        </Panel>
      </div>

      <div className="grid gap-4 xl:grid-cols-2">
        <Panel title="Portfolios" subtitle="The default verified-research portfolio is created on first read.">
          {portfolio.error && <ErrorState error={portfolio.error} retry={portfolio.reload} />}
          {portfolio.loading && !portfolio.data && <Loading />}
          {portfolio.data && <AutoTable rows={portfolioRows} maxColumns={6} empty="no portfolios" />}
        </Panel>

        <Panel title="Portfolio items" subtitle="Verified records and pending items.">
          {items.error && <ErrorState error={items.error} retry={items.reload} />}
          {items.loading && !items.data && <Loading />}
          {items.data && <AutoTable rows={itemRows} maxColumns={7} empty="no portfolio items yet" />}
        </Panel>
      </div>

      <div className="grid gap-4 xl:grid-cols-2">
        <Panel
          title="Record a typed value estimate"
          subtitle={`Estimate type is one of ${VALUE_TYPES}. ACTUAL and CONFIRMED need a source reference and a named human; nothing here is treated as earned until confirmed.`}
        >
          <div className="space-y-3">
            <TextField label="label" value={label} onChange={setLabel} placeholder="grant" />
            <TextField label="amount (INR)" value={amount} onChange={setAmount} placeholder="500000" />
            <TextField label="estimate type" value={estimateType} onChange={setEstimateType} hint={VALUE_TYPES} />
            <TextField label="basis" value={basis} onChange={setBasis} />
            <TextField label="source reference" value={sourceRef} onChange={setSourceRef} placeholder="required for ACTUAL" />
            <Button onClick={submitValue} disabled={addValue.busy || !label.trim() || !amount.trim()}>
              record estimate
            </Button>
            <ActionFeedback action={addValue} max={1200} />
          </div>
        </Panel>

        <Panel title="Value estimates" subtitle="Each estimate keeps its type, basis and source reference.">
          {estimates.error && <ErrorState error={estimates.error} retry={estimates.reload} />}
          {estimates.data && <AutoTable rows={estimateRows} maxColumns={7} empty="no value estimates yet" />}
        </Panel>
      </div>
    </div>
  );
}
