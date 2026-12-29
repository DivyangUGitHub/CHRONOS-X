import { describe, expect, it } from "vitest";
import { findReversal, loss } from "./decision";

describe("§8 cost-ranking reversal (hand check)", () => {
  it("order 9 has lower error but higher loss than order 12 at demand 10, cu 10, co 1", () => {
    expect([Math.abs(9 - 10), Math.abs(12 - 10)]).toEqual([1, 2]);
    expect([loss(9, 10, 10, 1), loss(12, 10, 10, 1)]).toEqual([10, 2]);
  });

  it("detects the reversal and ignores consistent rankings", () => {
    const nine = { policy: "a", qty: 9, abs_error: 1, loss: 10 };
    const twelve = { policy: "b", qty: 12, abs_error: 2, loss: 2 };
    expect(findReversal([twelve, nine])).toEqual([nine, twelve]);
    expect(findReversal([{ ...nine, loss: 1 }, twelve])).toBeNull();
  });
});
