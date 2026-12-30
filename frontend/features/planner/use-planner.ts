"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { z } from "zod";
import { request, WorkspaceError } from "@/features/account/request";
import {
  operationInputSchema, placeListSchema, planDetailSchema, planErrorCodeSchema, planListSchema, suggestionListSchema,
  type Notice, type Operation, type Place, type PlanDetail, type PlanInput, type PlanSummary, type Suggestion,
} from "./contracts";
import { errorText } from "./format";

export const PAGE_SIZE = 50;
export const plansPath = "/api/account/plans";
export type Options = { items: Suggestion[]; notices: Notice[] };
export type Places = { items: Place[]; notices: Notice[] };
export type Problem = { text: string; retry: (() => void) | null; reload: boolean };

/** Sends one operation. Repeating the call with the same input changes the plan only once. */
export const operationInput = (plan: PlanDetail, operation: Operation) =>
  operationInputSchema.parse({ operation_id: crypto.randomUUID(), expected_version: plan.version, operation });

const summaryOf = ({ id, title, destination, start_date, days, version, created_at, updated_at }: PlanDetail): PlanSummary =>
  ({ id, title, destination, start_date, days, version, created_at, updated_at });

/** A refused request changed nothing. Everything else (time-out, lost connection, server fault) leaves the result open. */
export function refusal(error: unknown): string | null {
  if (!(error instanceof WorkspaceError)) return null;
  const code = planErrorCodeSchema.safeParse(error.code);
  if (code.success) return errorText(code.data);
  if (error.status === 404) return "This plan was not found. It may have been deleted.";
  if (error.status === 409) return "The plan is in a different state now. Load it again.";
  if (error.status === 422 || error.status === 413) return "These values were not accepted. Check them and try again.";
  if (error.status === 429) return "Too many requests. Wait a moment and try again.";
  return null;
}

export function usePlanner(onSignedOut: () => void, enabled = true) {
  const [plans, setPlans] = useState<PlanSummary[] | null>(null);
  const [offset, setOffset] = useState(0);
  const [plan, setPlan] = useState<PlanDetail | null>(null);
  const [suggestions, setSuggestions] = useState<Options | null>(null);
  const [alternatives, setAlternatives] = useState<(Options & { stopId: string }) | null>(null);
  const [places, setPlaces] = useState<Places | null>(null);
  const [busy, setBusy] = useState(true);
  const [message, setMessage] = useState("");
  const [problem, setProblem] = useState<Problem | null>(null);
  // The state above is one render late for a double click; this flag is not.
  const running = useRef(false);
  const signedOut = useRef(onSignedOut);
  useEffect(() => { signedOut.current = onSignedOut; });

  /** One request at a time. A retry runs the same job again, so a change keeps its operation ID. */
  const run = useCallback(async function start(job: () => Promise<string>, unconfirmed: string): Promise<boolean> {
    if (running.current) return false;
    running.current = true; setBusy(true); setProblem(null); setMessage("");
    try { setMessage(await job()); return true; }
    catch (error) {
      if (error instanceof WorkspaceError && error.status === 401) { signedOut.current(); return false; }
      const refused = refusal(error);
      const conflict = error instanceof WorkspaceError && error.status === 409 && (error.code === "VERSION_CONFLICT" || !planErrorCodeSchema.safeParse(error.code).success);
      const temporary = error instanceof WorkspaceError && (error.code === "PLACE_UNAVAILABLE" || error.status === 429);
      const retry = refused === null || temporary ? () => void start(job, unconfirmed) : null;
      setProblem({ text: refused ?? unconfirmed, reload: conflict, retry });
      return false;
    } finally { running.current = false; setBusy(false); }
  }, []);

  const show = useCallback((next: PlanDetail | null) => {
    setPlan(next); setSuggestions(null); setAlternatives(null);
    if (next) setPlans((current) => current && (current.some((item) => item.id === next.id) ? current.map((item) => item.id === next.id ? summaryOf(next) : item) : [summaryOf(next), ...current]));
  }, []);
  const loadList = useCallback(async (nextOffset: number) => {
    const page = await request(nextOffset === 0 ? plansPath : `${plansPath}?offset=${nextOffset}`, planListSchema);
    setPlans(page.items); setOffset(nextOffset);
  }, []);

  const loadPlans = useCallback((nextOffset = 0) => run(async () => { await loadList(nextOffset); return ""; }, "Your day plans could not be loaded."), [run, loadList]);
  useEffect(() => {
    if (!enabled) return;
    // Deferred by one task, so that a mount that is thrown away at once sends nothing.
    const timer = setTimeout(() => void loadPlans(), 0);
    return () => clearTimeout(timer);
  }, [loadPlans, enabled]);

  const open = (id: string) => run(async () => {
    const next = await request(`${plansPath}/${id}`, planDetailSchema);
    show(next); setPlaces(null); return `${next.title} is open.`;
  }, "The plan could not be loaded.");

  return {
    plans, offset, plan, suggestions, alternatives, places, busy, message, problem, loadPlans, open,
    close: () => { if (!running.current) { show(null); setPlaces(null); setProblem(null); setMessage(""); void loadPlans(offset); } },
    create: (input: PlanInput) => {
      const once = { ...input, operation_id: crypto.randomUUID() };
      return run(async () => {
        const next = await request(plansPath, planDetailSchema, "POST", once);
        show(next); setPlaces(null); return `${next.title} is saved.`;
      }, "It is not certain that the plan was created. Trying again is safe: it is created only once.");
    },
    remove: (id: string) => run(async () => {
      await request(`${plansPath}/${id}`, z.null(), "DELETE");
      setPlans((current) => current?.filter((item) => item.id !== id) ?? null);
      setPlan((current) => current?.id === id ? null : current);
      return "The plan is deleted.";
    }, "It is not certain that the plan was deleted. Reload the list to check."),
    change: (operation: Operation) => {
      if (!plan) return Promise.resolve(false);
      const input = operationInput(plan, operation);
      return run(async () => {
        const next = await request(`${plansPath}/${plan.id}/operations`, planDetailSchema, "POST", input);
        show(next);
        return `Saved as version ${next.version}. ${next.changes.length === 1 ? "1 stop" : `${next.changes.length} stops`} changed.`;
      }, "It is not certain that the change was saved. Trying again is safe: it is applied only once.");
    },
    loadSuggestions: () => plan && run(async () => {
      setSuggestions(await request(`${plansPath}/${plan.id}/suggestions`, suggestionListSchema)); return "Suggestions loaded.";
    }, "Suggestions could not be loaded."),
    loadAlternatives: (stopId: string) => plan && run(async () => {
      setAlternatives({ stopId, ...await request(`${plansPath}/${plan.id}/stops/${stopId}/alternatives`, suggestionListSchema) }); return "Alternatives loaded.";
    }, "Alternatives could not be loaded."),
    closeAlternatives: () => setAlternatives(null),
    loadPlaces: () => plan && run(async () => {
      setPlaces(await request(`${plansPath}/${plan.id}/places`, placeListSchema)); return "Places loaded.";
    }, "Places could not be loaded."),
  };
}
export type PlannerState = ReturnType<typeof usePlanner>;
