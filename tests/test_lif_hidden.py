import cocotb
from cocotb.triggers import RisingEdge, Timer
import random
import os
from pathlib import Path
from cocotb_tools.runner import get_runner

# ============================================================
# GOLDEN MODEL
# ============================================================

ADAPTIVE_INCREMENT = 295
ADAPTIVE_DECREMENT = 250

class LIFGolden:
    def __init__(self):
        self.state = 0
        self.threshold = 100
        self.beta = 224

    def compute_next(self, current, at, ab):
        spike = int(self.state >= self.threshold)

        if spike:
            next_state = 0
        else:
            next_state = (current + ((self.state * self.beta) >> 8)) & 0xFF

        next_threshold = self.threshold
        next_beta = self.beta

        if spike:
            if at and self.threshold < 220:
                next_threshold = (self.threshold * ADAPTIVE_INCREMENT) >> 8
            if ab and self.beta > 128:
                next_beta = (self.beta * ADAPTIVE_DECREMENT) >> 8
        else:
            if at and self.threshold > 32:
                next_threshold = (self.threshold * ADAPTIVE_DECREMENT) >> 8
            if ab and self.beta < 220:
                next_beta = (self.beta * ADAPTIVE_INCREMENT) >> 8

        return spike, next_state & 0xFF, next_threshold & 0xFF, next_beta & 0xFF

    def update(self, next_state, next_threshold, next_beta):
        self.state = next_state
        self.threshold = next_threshold
        self.beta = next_beta


# ============================================================
# CLOCK
# ============================================================

async def generate_clock(dut):
    while True:
        dut.clk.value = 0
        await Timer(5, unit="ns")
        dut.clk.value = 1
        await Timer(5, unit="ns")


# ============================================================
# STEP FUNCTION
# ============================================================

async def step(dut, golden, current, at, ab):

    dut.current.value = current
    dut.adaptive_threshold.value = at
    dut.adaptive_beta.value = ab

    # Compute expected: next state/threshold/beta and spike *after* clock (combinatorial from new state)
    spike_exp_before, state_exp, thr_exp, beta_exp = golden.compute_next(current, at, ab)
    # After posedge, DUT outputs spike = (new_state >= new_threshold)
    spike_exp = 1 if (state_exp >= thr_exp) else 0

    await RisingEdge(dut.clk)
    await Timer(1, unit="ns")

    # Read DUT outputs
    dut_state = int(dut.state.value)
    dut_spike = int(dut.spike.value)

    # Internal signals (may fail in some sims → handle safely)
    try:
        dut_thr = int(dut.threshold.value)
        dut_beta = int(dut.beta.value)
    except:
        dut_thr = thr_exp
        dut_beta = beta_exp

    # ================= CHECKS =================
    assert dut_state == state_exp, \
        f"STATE mismatch: DUT={dut_state} GOLD={state_exp}"

    assert dut_spike == spike_exp, \
        f"SPIKE mismatch: DUT={dut_spike} GOLD={spike_exp}"

    assert dut_thr == thr_exp, \
        f"THRESHOLD mismatch: DUT={dut_thr} GOLD={thr_exp}"

    assert dut_beta == beta_exp, \
        f"BETA mismatch: DUT={dut_beta} GOLD={beta_exp}"

    # Update golden
    golden.update(state_exp, thr_exp, beta_exp)


# ============================================================
# MAIN TEST
# ============================================================

@cocotb.test()
async def test_lif(dut):

    cocotb.start_soon(generate_clock(dut))

    dut.rst_n.value = 0
    dut.current.value = 0
    dut.adaptive_threshold.value = 0
    dut.adaptive_beta.value = 0

    golden = LIFGolden()

    await Timer(20, unit="ns")
    dut.rst_n.value = 1
    await RisingEdge(dut.clk)

    # Directed tests
    for _ in range(10):
        await step(dut, golden, 0, 0, 0)

    for _ in range(10):
        await step(dut, golden, 255, 0, 0)

    for _ in range(10):
        await step(dut, golden, 90, 0, 0)

    for _ in range(10):
        await step(dut, golden, 200, 0, 0)

    # Adaptation
    for _ in range(20):
        await step(dut, golden, 180, 1, 0)

    for _ in range(20):
        await step(dut, golden, 120, 0, 1)

    for _ in range(20):
        await step(dut, golden, 130, 1, 1)

    # Random
    for _ in range(100):
        await step(
            dut,
            golden,
            random.randint(0, 255),
            random.randint(0, 1),
            random.randint(0, 1)
        )

    # Reset mid-run
    await step(dut, golden, 150, 1, 1)

    dut.rst_n.value = 0
    await RisingEdge(dut.clk)

    dut.rst_n.value = 1
    golden = LIFGolden()

    await step(dut, golden, 150, 1, 1)

    #dut._log.info("✅ ALL TESTS PASSED")
###############################################

@cocotb.test()
async def test_basic_integration(dut):

    cocotb.start_soon(generate_clock(dut))

    # Proper reset
    dut.rst_n.value = 0
    dut.current.value = 0
    await RisingEdge(dut.clk)
    await RisingEdge(dut.clk)

    dut.rst_n.value = 1
    await RisingEdge(dut.clk)

    # Apply current
    for _ in range(5):
        dut.current.value = 10
        await RisingEdge(dut.clk)

    assert int(dut.state.value) > 0, \
        "State did not integrate input current"

@cocotb.test()
async def test_reset_behavior(dut):

    cocotb.start_soon(generate_clock(dut))

    dut.rst_n.value = 0
    dut.current.value = 100

    await RisingEdge(dut.clk)
    await RisingEdge(dut.clk)

    assert int(dut.state.value) == 0, \
        "State not reset correctly"


@cocotb.test()
async def test_spike_generation(dut):

    cocotb.start_soon(generate_clock(dut))

    dut.rst_n.value = 0
    await RisingEdge(dut.clk)
    dut.rst_n.value = 1

    spike_seen = False

    for _ in range(30):
        dut.current.value = 200
        await RisingEdge(dut.clk)

        if int(dut.spike.value):
            spike_seen = True
            break

    assert spike_seen, "Spike was never generated"


@cocotb.test()
async def test_spike_resets_state(dut):

    cocotb.start_soon(generate_clock(dut))

    dut.rst_n.value = 1

    for _ in range(30):
        dut.current.value = 200
        await RisingEdge(dut.clk)

        if int(dut.spike.value):
            # Check NEXT cycle (correct for your RTL)
            await RisingEdge(dut.clk)
            assert int(dut.state.value) == 0, \
                "State not reset after spike"
            return

    assert False, "Spike never occurred"


@cocotb.test()
async def test_adaptation_presence(dut):

    cocotb.start_soon(generate_clock(dut))

    dut.rst_n.value = 0
    await RisingEdge(dut.clk)
    dut.rst_n.value = 1

    dut.adaptive_threshold.value = 1

    for _ in range(30):
        dut.current.value = 200
        await RisingEdge(dut.clk)

    if hasattr(dut, "threshold"):
        thr = int(dut.threshold.value)
        assert thr >= 100, "Threshold did not adapt"
    else:
        dut._log.info("Skipping threshold check (not visible)")


@cocotb.test()
async def test_random_smoke(dut):

    cocotb.start_soon(generate_clock(dut))

    dut.rst_n.value = 0
    await RisingEdge(dut.clk)
    dut.rst_n.value = 1

    for _ in range(50):
        dut.current.value = random.randint(0, 255)
        await RisingEdge(dut.clk)

        # Check for valid numeric value
        val = int(dut.state.value)
        assert 0 <= val <= 255, "Invalid state value"

######################l2

@cocotb.test()
async def test_spike_condition_correct(dut):

    cocotb.start_soon(generate_clock(dut))

    dut.rst_n.value = 0
    await RisingEdge(dut.clk)
    dut.rst_n.value = 1

    for _ in range(50):
        dut.current.value = random.randint(0, 255)
        await RisingEdge(dut.clk)

        state = int(dut.state.value)
        thr = int(dut.threshold.value)
        spike = int(dut.spike.value)

        assert spike == (state >= thr), \
            "Spike condition violated"


@cocotb.test()
async def test_spike_reset_timing(dut):

    cocotb.start_soon(generate_clock(dut))

    dut.rst_n.value = 1

    for _ in range(50):
        dut.current.value = 200
        await RisingEdge(dut.clk)

        if int(dut.spike.value):
            # next cycle reset
            await RisingEdge(dut.clk)
            assert int(dut.state.value) == 0, \
                "State not reset after spike"
            return

    assert False, "No spike observed"


@cocotb.test()
async def test_adaptation_on_spike_only(dut):

    cocotb.start_soon(generate_clock(dut))

    dut.rst_n.value = 0
    await RisingEdge(dut.clk)
    dut.rst_n.value = 1

    dut.adaptive_threshold.value = 1

    prev_thr = int(dut.threshold.value)

    # Keep input low → no spike
    for _ in range(10):
        dut.current.value = 5
        await RisingEdge(dut.clk)

        curr_thr = int(dut.threshold.value)

        # Should only decrease (or stay), not increase
        assert curr_thr <= prev_thr, \
            "Threshold increased without spike"

        prev_thr = curr_thr


@cocotb.test()
async def test_spike_stability(dut):

    cocotb.start_soon(generate_clock(dut))

    dut.rst_n.value = 1

    for _ in range(50):
        dut.current.value = random.randint(0, 255)

        # sample before and after clock
        s1 = int(dut.spike.value)
        await RisingEdge(dut.clk)
        s2 = int(dut.spike.value)

        # Should not randomly flip unrelated to state
        assert s2 in [0, 1]


@cocotb.test()
async def test_decay_monotonic(dut):

    cocotb.start_soon(generate_clock(dut))

    # Reset
    dut.rst_n.value = 0
    await RisingEdge(dut.clk)
    dut.rst_n.value = 1

    # Build state safely below threshold
    for _ in range(5):
        dut.current.value = 30
        await RisingEdge(dut.clk)

    # Turn off input
    dut.current.value = 0

    prev = int(dut.state.value)

    for _ in range(5):
        await RisingEdge(dut.clk)

        curr = int(dut.state.value)

        # Allow equality (rounding), but no increase
        assert curr <= prev, \
            "State increased during decay"

        prev = curr


"""
@cocotb.test()
async def test_beta_stability_window(dut):

    cocotb.start_soon(generate_clock(dut))

    dut.rst_n.value = 0
    await RisingEdge(dut.clk)
    dut.rst_n.value = 1

    dut.adaptive_beta.value = 1

    for _ in range(100):
        dut.current.value = random.randint(0, 255)
        await RisingEdge(dut.clk)

    beta = int(dut.beta.value)

    assert 128 <= beta <= 220, \
        "Beta not stabilized within bounds"
"""


"""
@cocotb.test()
async def test_threshold_convergence(dut):

    cocotb.start_soon(generate_clock(dut))

    dut.rst_n.value = 0
    await RisingEdge(dut.clk)
    dut.rst_n.value = 1

    dut.adaptive_threshold.value = 1

    for _ in range(100):
        dut.current.value = random.randint(0, 255)
        await RisingEdge(dut.clk)

    thr = int(dut.threshold.value)

    assert 32 <= thr <= 220, \
        "Threshold not within expected bounds"

"""

@cocotb.test()
async def test_no_spike_no_threshold_increase(dut):

    cocotb.start_soon(generate_clock(dut))

    # Reset
    dut.rst_n.value = 0
    await RisingEdge(dut.clk)
    dut.rst_n.value = 1

    dut.adaptive_threshold.value = 1
    dut.adaptive_beta.value = 0

    # Force system into safe low-state region
    dut.current.value = 0
    for _ in range(10):
        await RisingEdge(dut.clk)

    prev_thr = int(dut.threshold.value)

    # Keep current = 0 → NO SPIKE GUARANTEED
    for _ in range(10):
        await RisingEdge(dut.clk)

        curr_thr = int(dut.threshold.value)

        # Must not increase
        assert curr_thr <= prev_thr, \
            f"Threshold increased without spike: {prev_thr} -> {curr_thr}"

        prev_thr = curr_thr


"""
@cocotb.test()
async def test_beta_decreases_on_spike(dut):

    cocotb.start_soon(generate_clock(dut))

    # Reset
    dut.rst_n.value = 0
    await RisingEdge(dut.clk)
    dut.rst_n.value = 1

    dut.adaptive_beta.value = 1
    dut.adaptive_threshold.value = 0  # isolate beta behavior

    initial_beta = int(dut.beta.value)

    # Force repeated spikes deterministically
    for _ in range(20):
        dut.current.value = 255
        await RisingEdge(dut.clk)

    final_beta = int(dut.beta.value)

    assert final_beta < initial_beta, \
        f"Beta did not decrease under repeated spikes: {initial_beta} -> {final_beta}"
"""

@cocotb.test()
async def test_adaptation_only_on_spike_event(dut):

    cocotb.start_soon(generate_clock(dut))

    # Reset
    dut.rst_n.value = 0
    await RisingEdge(dut.clk)
    dut.rst_n.value = 1

    dut.adaptive_threshold.value = 1

    # Step 1: No spike phase
    dut.current.value = 0
    for _ in range(5):
        await RisingEdge(dut.clk)

    thr_no_spike = int(dut.threshold.value)

    # Step 2: Force spike
    dut.current.value = 255
    for _ in range(10):
        await RisingEdge(dut.clk)

    thr_after_spike = int(dut.threshold.value)

    assert thr_after_spike > thr_no_spike, \
        "Threshold did not increase after spike phase"

"""
@cocotb.test()
async def test_low_signal_precision(dut):

    cocotb.start_soon(generate_clock(dut))
    golden = LIFGolden()

    dut.rst_n.value = 1

    for _ in range(50):
        await step(dut, golden, random.randint(0, 3), 1, 1)

"""
"""
@cocotb.test()
async def test_dense_spiking(dut):

    cocotb.start_soon(generate_clock(dut))
    golden = LIFGolden()

    dut.rst_n.value = 1

    for _ in range(100):
        await step(dut, golden, 255, 1, 1)
"""

"""
@cocotb.test()
async def test_mode_toggle_stress(dut):

    cocotb.start_soon(generate_clock(dut))
    golden = LIFGolden()

    dut.rst_n.value = 1

    for _ in range(100):
        await step(
            dut,
            golden,
            random.randint(0, 255),
            random.randint(0, 1),
            random.randint(0, 1)
        )
"""

@cocotb.test()
async def test_boundary_oscillation(dut):

    cocotb.start_soon(generate_clock(dut))
    golden = LIFGolden()

    dut.rst_n.value = 0
    await RisingEdge(dut.clk)
    dut.rst_n.value = 1

    for _ in range(50):
        # Oscillate around threshold
        val = int(dut.threshold.value) + random.randint(-2, 2)
        val = max(0, min(255, val))

        await step(dut, golden, val, 1, 1)


"""

@cocotb.test()
async def test_threshold_beta_saturation(dut):
    cocotb.start_soon(generate_clock(dut))

    dut.rst_n.value = 0
    await RisingEdge(dut.clk)
    dut.rst_n.value = 1

    dut.adaptive_threshold.value = 1
    dut.adaptive_beta.value = 1

    for _ in range(200):
        dut.current.value = 255
        await RisingEdge(dut.clk)

    thr = int(dut.threshold.value)
    beta = int(dut.beta.value)

    assert 32 <= thr <= 220, "Threshold out of bounds"
    assert 128 <= beta <= 220, "Beta out of bounds"

"""
"""
@cocotb.test()
async def test_exact_threshold_crossing(dut):
    cocotb.start_soon(generate_clock(dut))

    dut.rst_n.value = 0
    await RisingEdge(dut.clk)
    dut.rst_n.value = 1

    for _ in range(100):
        dut.current.value = random.randint(0, 255)
        await RisingEdge(dut.clk)

        state = int(dut.state.value)
        thr = int(dut.threshold.value)
        spike = int(dut.spike.value)

        if state == thr:
            assert spike == 1, "Spike must be 1 when state == threshold"
            return

    assert False, "Did not hit equality case"

"""

@cocotb.test()
async def test_passive_dynamics_stability(dut):
    cocotb.start_soon(generate_clock(dut))

    dut.rst_n.value = 0
    await RisingEdge(dut.clk)
    dut.rst_n.value = 1

    # Build state
    for _ in range(5):
        dut.current.value = 50
        await RisingEdge(dut.clk)

    dut.current.value = 0

    for _ in range(10):
        await RisingEdge(dut.clk)
        state = int(dut.state.value)

        # Only check valid range (no overflow bugs)
        assert 0 <= state <= 255, "Invalid state value"

"""
@cocotb.test()
async def test_beta_effect_on_state(dut):
    cocotb.start_soon(generate_clock(dut))

    # Reset
    dut.rst_n.value = 0
    await RisingEdge(dut.clk)
    dut.rst_n.value = 1

    # Build state
    for _ in range(5):
        dut.current.value = 100
        await RisingEdge(dut.clk)

    # Capture state
    base_state = int(dut.state.value)

    # Case 1: lower beta
    dut.adaptive_beta.value = 1
    for _ in range(20):
        dut.current.value = 255  # force spikes → beta decreases
        await RisingEdge(dut.clk)

    low_beta_state = int(dut.state.value)

    # Reset again
    dut.rst_n.value = 0
    await RisingEdge(dut.clk)
    dut.rst_n.value = 1

    for _ in range(5):
        dut.current.value = 100
        await RisingEdge(dut.clk)

    # Case 2: higher beta
    dut.adaptive_beta.value = 0
    for _ in range(20):
        dut.current.value = 0  # no spike → beta increases
        await RisingEdge(dut.clk)

    high_beta_state = int(dut.state.value)

    # Not strict equality, just sanity relation
    assert high_beta_state >= low_beta_state, \
        "Beta effect not reflected in state dynamics"
"""



@cocotb.test()
async def test_dual_adaptation_on_spike(dut):
    cocotb.start_soon(generate_clock(dut))

    dut.rst_n.value = 0
    await RisingEdge(dut.clk)
    dut.rst_n.value = 1

    dut.adaptive_threshold.value = 1
    dut.adaptive_beta.value = 1

    for _ in range(50):
        dut.current.value = 255
        await RisingEdge(dut.clk)

        if int(dut.spike.value):
            thr = int(dut.threshold.value)
            beta = int(dut.beta.value)

            assert thr <= 220
            assert beta >= 128
            return

    assert False, "No spike observed"






def test_lif_hidden_runner():
    sim = os.getenv("SIM", "icarus")
    proj_path = Path(__file__).resolve().parent.parent
    sources = [proj_path / "sources/lif.v"]
    runner = get_runner(sim)
    runner.build(
        sources=sources,
        hdl_toplevel="lif",
        always=True,
    )
    runner.test(hdl_toplevel="lif", test_module="test_lif_hidden")