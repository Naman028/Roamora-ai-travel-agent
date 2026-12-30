"use client";
import { Component, type ReactNode } from "react";
import { remainingText, type Block, type BlockType } from "./blocks";
import { BudgetPlanner } from "./budget-card";
import { DestinationCard } from "./place-cards";
import { words, type LabelKey, type Language, type Words } from "./labels";
import { EventCards, FactCards, FlightCards, HotelCards } from "./offer-cards";
import { AnswerText } from "./text";
import { ItineraryCard, TripFacts, Unchecked } from "./trip-cards";
import { WeatherCard } from "./weather-card";
import "./answers.css";

/** What a card may do. Everything goes through the normal chat, map and planner; a card never changes a saved trip itself. */
export type AnswerActions = { onAsk?: (question: string) => void; onOpenMap?: ((day: number) => void) | null };
type Show<T extends BlockType> = (block: Block<T>, words: Words, actions: AnswerActions) => ReactNode;

const cards: { [T in BlockType]: Show<T> } = {
  destination: (block, words) => <DestinationCard {...block} words={words} />,
  trip: (block, words) => <TripFacts {...block} words={words} />,
  weather: (block, words) => <WeatherCard {...block} words={words} />,
  itinerary: (block, words, { onOpenMap }) => <ItineraryCard {...block} words={words} onOpenMap={onOpenMap} />,
  budget: (block, words, { onAsk }) => <BudgetPlanner {...block} words={words} onAsk={onAsk} />,
  hotels: (block, words) => <HotelCards {...block} words={words} />,
  flights: (block, words) => <FlightCards {...block} words={words} />,
  events: (block, words) => <EventCards {...block} words={words} />,
  facts: (block, words) => <FactCards {...block} words={words} />,
  unchecked: (block, words) => <Unchecked {...block} words={words} />,
};

function show<T extends BlockType>(block: Block<T>, words: Words, actions: AnswerActions): ReactNode {
  const type: T = block.type;
  return cards[type](block, words, actions);
}

/** One note for the whole answer, however many cards it has. */
function noteFor(blocks: Block[]): LabelKey | null {
  if (blocks.some(({ type }) => type === "itinerary")) return "draft";
  return blocks.some(({ type }) => type === "hotels" || type === "flights" || type === "events") ? "prices_change" : null;
}

/** A card that breaks disappears; the text and the other cards stay. */
class Safe extends Component<{ children: ReactNode; onBreak: () => void }, { broken: boolean }> {
  state = { broken: false };
  static getDerivedStateFromError() { return { broken: true }; }
  componentDidCatch() { this.props.onBreak(); }
  render() { return this.state.broken ? null : this.props.children; }
}

/** An answer as text and cards. Blocks have one card per kind, so they can also arrive one after the other. */
export class RichAnswer extends Component<{ text: string; blocks: Block[]; language: Language; actions?: AnswerActions }, { broken: boolean }> {
  state = { broken: false };
  render() {
    const { text, blocks, language, actions = {} } = this.props;
    const own = words(language);
    const note = noteFor(blocks);
    // With a broken card the whole text is shown, because nothing else lists its content.
    return <>
      <AnswerText text={this.state.broken ? text : remainingText(text, blocks)} newTab={own.say("new_tab")} />
      {blocks.length > 0 ? <div className="answer" lang={language}>
        {blocks.map((block) => <Safe key={block.type} onBreak={() => this.setState({ broken: true })}>{show(block, own, actions)}</Safe>)}
        {note ? <p className="answer__fine">{own.say(note)}</p> : null}
      </div> : null}
    </>;
  }
}
