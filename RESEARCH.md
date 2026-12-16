# Mouse-to-Analog-Stick Conversion: Algorithm Research

Deep research for the PS5 KBM adapter project. Covers filtering, smoothing, acceleration
curves, deadzone compensation, and the approaches used by commercial/open-source adapters.

---

## 1. Kalman Filter for Mouse Smoothing

### What It Is
The Kalman filter is a recursive estimator that predicts the next state of a system and
corrects that prediction using noisy measurements. It maintains a state estimate and an
uncertainty (covariance) matrix.

### Core Equations

**Predict step:**
```
x_predicted = A * x_previous + B * u
P_predicted = A * P_previous * A^T + Q
```

**Update step:**
```
K = P_predicted * C^T * (C * P_predicted * C^T + R)^(-1)    // Kalman gain
x_updated = x_predicted + K * (measurement - C * x_predicted)
P_updated = (I - K * C) * P_predicted
```

Where:
- `x` = state vector (e.g., [position_x, velocity_x, position_y, velocity_y])
- `A` = state transition matrix (how state evolves)
- `Q` = process noise covariance (how much we trust our model)
- `R` = measurement noise covariance (how noisy the mouse is)
- `K` = Kalman gain (automatically balances prediction vs measurement)

### Application to Mouse Input

For a 2D mouse, the state vector could be:
```
x = [pos_x, vel_x, pos_y, vel_y]

A = [[1, dt, 0,  0],    // pos_x = pos_x + vel_x * dt
     [0,  1, 0,  0],    // vel_x = vel_x (constant velocity model)
     [0,  0, 1, dt],    // pos_y = pos_y + vel_y * dt
     [0,  0, 0,  1]]    // vel_y = vel_y
```

**Pros:**
- Provides PREDICTION (can estimate where the mouse is going 1-2 frames ahead)
- Optimal noise reduction for Gaussian noise
- Automatically adapts the smoothing amount via the Kalman gain
- Gives velocity estimate "for free" alongside position

**Cons:**
- Heavier computation than simple EMA (matrix operations per frame)
- Assumes Gaussian noise and linear dynamics (mouse movement is neither)
- The constant-velocity model lags during sudden direction changes
- Tuning Q and R matrices is non-trivial
- Overkill for our use case where we already have clean mouse data

### Verdict
**Not recommended as the primary filter.** Mouse sensors already output clean digital
counts -- there's no sensor noise to filter. The prediction capability is interesting
but adds 1-2ms of perceived latency reduction at the cost of overshoot on direction
changes. A simpler adaptive filter (see 1-Euro below) achieves better results.

However, a **simplified 1D Kalman** on each axis could be useful specifically for the
velocity estimation needed by acceleration curves.

---

## 2. Exponential Moving Average (EMA) vs Double EMA

### Single EMA
```
y[n] = alpha * x[n] + (1 - alpha) * y[n-1]
```

**Transfer function:** `H(z) = alpha / (1 - (1-alpha) * z^(-1))`

**Cutoff frequency:** `fc = arccos((alpha^2 + 2*alpha - 2) / (2*alpha - 2)) / (2*pi)`

For alpha=0.25 at 1000Hz polling: cutoff ~ 46 Hz.

Properties:
- Simple, O(1) per sample
- Introduces lag proportional to 1/alpha
- Fixed tradeoff between smoothness and responsiveness

### Double EMA (DEMA)
```
s1[n] = alpha * x[n] + (1 - alpha) * s1[n-1]     // first EMA
s2[n] = alpha * s1[n] + (1 - alpha) * s2[n-1]     // second EMA on first
dema[n] = 2 * s1[n] - s2[n]                        // trend-corrected output
```

DEMA reduces lag compared to single EMA by extrapolating the trend, but can overshoot
during sudden stops. It's essentially a linear predictor.

### Frame-Rate Independent EMA

Critical formula for variable polling rates:
```
alpha = 1 - f^(dt)           // f = remaining fraction per second (0 < f < 1)
y = lerp(y, target, alpha)   // equivalent: y = alpha * target + (1-alpha) * y
```

Or equivalently:
```
y = lerp(target, y, exp2(-rate * dt))
```

Where `rate` controls convergence speed (rate=1.0 means halfway to target per second).

### Comparison for Our Use Case

| Aspect | Single EMA | Double EMA |
|--------|-----------|------------|
| Lag | More | Less |
| Overshoot | None | Can overshoot on direction change |
| Complexity | O(1) | O(1), slightly more state |
| Smoothness | Good | Good but can oscillate |
| Best for | Smoothing stick output | Predicting mouse trajectory |

### Verdict
**Single EMA with adaptive alpha is the best choice** (see 1-Euro filter in section below).
DEMA is useful if prediction/latency-hiding is needed but overshoots on flick shots.

---

## 3. Butterworth Low-Pass Filter

### What It Is
A maximally-flat magnitude response filter -- no ripples in the passband. The squared
amplitude response of an Nth-order Butterworth:

```
|H(f)|^2 = 1 / (1 + (f/fc)^(2N))
```

### Digital Implementation (2nd Order via Bilinear Transform)

The bilinear transform maps analog poles to digital domain:
```
s = c * (1 - z^(-1)) / (1 + z^(-1))
c = cot(pi * fc / fs)                  // fs = sample rate
```

For a 2nd-order Butterworth at cutoff fc with sample rate fs:
```
c = 1 / tan(pi * fc / fs)
a0 = 1 + sqrt(2)*c + c*c
b0 = 1 / a0
b1 = 2 / a0
b2 = 1 / a0
a1 = 2 * (1 - c*c) / a0
a2 = (1 - sqrt(2)*c + c*c) / a0

y[n] = b0*x[n] + b1*x[n-1] + b2*x[n-2] - a1*y[n-1] - a2*y[n-2]
```

### Pros and Cons for Our Use Case

**Pros:**
- Very clean frequency-domain behavior
- No passband ripple (smooth response)
- Well-characterized group delay
- Higher order = sharper cutoff

**Cons:**
- Fixed cutoff frequency -- doesn't adapt to mouse speed
- Requires consistent sample rate (coefficients must be recalculated if rate changes)
- More state (needs x[n-1], x[n-2], y[n-1], y[n-2])
- Group delay is constant but non-zero -- adds latency to ALL movements equally

### Verdict
**Not ideal as the primary filter.** The fixed cutoff is the killer -- fast flicks need
high cutoff (responsive), slow aim needs low cutoff (smooth). An adaptive approach like
the 1-Euro filter is strictly better. However, a Butterworth could be used as a final
output stage to eliminate any remaining high-frequency stepping artifacts.

---

## 4. Velocity-Based vs Position-Based Mapping

This is THE fundamental architectural decision for a mouse-to-stick adapter.

### Velocity-Based (GIMX Approach)
```
mouse velocity (dx/dt) -> acceleration curve -> stick position
```

How it works:
1. Read mouse delta (dx, dy) per frame
2. Compute velocity (magnitude of delta vector)
3. Apply response curve: `stick_magnitude = mul * |velocity|^exponent`
4. Add deadzone offset: `stick_output = deadzone + stick_magnitude`
5. Apply direction from mouse angle
6. When mouse stops, stick returns to center

This is what GIMX does (confirmed from source code analysis):
```c
// GIMX core formula
z = multiplier * copysign(pow(fabs(val), exp), val);  // acceleration
z = dz + z;  // deadzone compensation
```

**Pros:** Simple, low latency, intuitive "faster mouse = more stick"
**Cons:** Impossible to do slow, sustained turns (the game expects held stick for that)

### Position-Based / "Translate" (XIM Approach)
```
mouse distance -> stick position held over time -> game rotation
```

How it works:
1. Read mouse delta
2. Calculate the in-game rotation the mouse "requested"
3. Determine what stick position, held for how long, would produce that rotation
4. Set stick to that position for the calculated duration
5. Gradually release stick back to center

The key insight: **The game has its own response curve that maps stick position to
camera rotation speed.** XIM's "Smart Translator" reverses this curve:

```
desired_rotation = mouse_delta * sensitivity
game_rotation_speed = game_response_curve(stick_position)
required_time = desired_rotation / game_rotation_speed
```

XIM reads the game's response curve via "Ballistics Editor" testing, then inverts it.

**Pros:**
- Can perfectly match PC mouse feel if game curve is accurately captured
- Supports slow, sustained turns (holds stick at low values)
- Per-game optimization possible

**Cons:**
- Requires knowing/measuring each game's response curve
- More complex state machine
- Latency from the "hold duration" calculation
- The game's curve may be non-linear and hard to invert

### Verdict
**Velocity-based is simpler and works well for fast-paced shooters.** The XIM translate
approach is theoretically superior but requires per-game curve calibration. For a first
implementation, velocity-based with good smoothing is the way to go. The translate
approach can be added later as an advanced mode.

---

## 5. Acceleration Curves

The response curve maps mouse speed to stick output magnitude.

### Linear
```
output = clamp(input * multiplier, 0, 1)
```
Simple but poor. Slow movements feel too sensitive, fast movements hit the clamp.

### Power/Polynomial (GIMX uses this)
```
output = multiplier * |input|^exponent
```
- exponent < 1: More sensitivity at low speeds (like "mouse acceleration")
- exponent = 1: Linear
- exponent > 1: Less sensitivity at low speeds (precision mode)

GIMX default exponent is typically around 1.0-2.0.

### Logarithmic
```
output = multiplier * log(1 + input * scale)
```
Good dynamic range compression. Gentle at low speeds, compresses high speeds.

### Sigmoid (Current Implementation - Dino Dini's Tunable)
```
sigmoid(x, k) = (x - k*x) / (k - 2*k*|x| + 1)
```
- k < 0: Acceleration (concave, mouse-like feel)
- k = 0: Linear
- k > 0: Deceleration (convex, controller-like feel)

Currently using k=-0.3 in fast_stick.c.

### S-Curve (Best of Both Worlds)
```
// Attempt: slow at low input, fast through middle, capped at high
if x < threshold_low:
    output = x * low_mult        // precision zone
elif x < threshold_high:
    output = remap(x, mid_mult)  // fast zone
else:
    output = 1.0                 // full tilt
```

### Comparison Table

| Curve | Low Speed | Mid Speed | High Speed | Feel |
|-------|-----------|-----------|------------|------|
| Linear | Even | Even | Even | Flat, unnatural |
| Power (exp=0.5) | Sensitive | Medium | Compressed | Mouse-like |
| Power (exp=2.0) | Precise | Medium | Aggressive | Precision aim |
| Logarithmic | Sensitive | Medium | Compressed | Smooth, natural |
| Sigmoid (k=-0.3) | Gentle accel | Balanced | Compressed | Best balance |
| S-Curve | Very precise | Fast | Capped | Pro-level aim |

### Verdict
**The current sigmoid approach (k=-0.3) is solid.** For fine-tuning, consider:
- Making `k` configurable per-user
- Adding a "precision zone" for the first few counts of mouse movement
- The GIMX power function `|v|^exp` with exp=1.2-1.5 is also excellent

---

## 6. The "Translate" Approach (XIM Deep Dive)

### How XIM Smart Translator Works

1. **Game Curve Capture**: For each game, XIM community members create a "Ballistics
   Curve" by testing stick inputs and measuring resulting camera rotation speed.

2. **Curve Inversion**: The translator inverts this curve:
   ```
   Given: game_curve(stick_pos) -> rotation_speed
   Compute: inverse_curve(desired_rotation_speed) -> required_stick_pos
   ```

3. **Mouse Delta Processing**:
   ```
   desired_rotation = mouse_dx * user_sensitivity
   stick_position = inverse_curve(desired_rotation / dt)
   output_stick = stick_position  // held for one frame
   ```

4. **Synchronize**: This mapping is synchronized to the game's own input polling to
   minimize the mismatch between "what we output" and "what the game reads."

### Why It Feels Better Than Simple Velocity Mapping

In velocity mapping, a constant mouse speed produces a constant stick position, but the
game's non-linear response curve means the rotation speed isn't proportional to what the
user expects. XIM compensates for the game's non-linearity.

### Implementation Sketch (Without Game Curves)

Even without per-game curves, we can assume a "typical" game curve:
```python
def typical_game_curve(stick_pos):
    """Approximate game response: slow start, ramps up"""
    return stick_pos ** 1.5 * max_rotation_speed

def inverse_game_curve(desired_speed):
    """Invert: what stick position gives this speed?"""
    return (desired_speed / max_rotation_speed) ** (1/1.5)
```

This is essentially what the power/exponent curve does, but framed differently.

### Verdict
The translate approach and power-curve velocity mapping converge to the same thing if
you pick the right exponent. The real XIM advantage is per-game curve calibration.

---

## 7. Circular Deadzone Compensation

### The Problem
Console games ignore small stick movements (the "deadzone"). Typically 10-15% of the
stick range. If we output stick values inside the deadzone, the game ignores them.

### Types of Deadzones in Games

**Axial (per-axis):** Each axis has independent deadzone. Square shape.
```
if |x| < dz: x = 0
if |y| < dz: y = 0
```

**Radial (magnitude-based):** Uses the length of the (x,y) vector. Circular shape.
```
mag = sqrt(x*x + y*y)
if mag < dz: x = y = 0
```

**Scaled Radial (remapped):** After deadzone check, rescale output to use full range.
```
mag = sqrt(x*x + y*y)
if mag < dz: x = y = 0
else:
    scale = (mag - dz) / (1 - dz)
    x = x / mag * scale
    y = y / mag * scale
```

### Our Compensation Strategy

Since we don't know which deadzone type the game uses, the safest approach is to
**always output values outside the deadzone**:

```
// Current approach in fast_stick.c:
stick_mag = deadzone + curved_mag * (1.0 - deadzone)
```

This maps our [0,1] output range to [deadzone, 1.0], ensuring we always exceed the
game's deadzone. The mapping is:
```
game_sees = deadzone + our_output * (1.0 - deadzone)
```

### GIMX's 2D Circular Deadzone Handling

GIMX adjusts deadzones based on the angle of input:
```c
// For circular deadzones, scale each axis by its angular component
if (shape == E_SHAPE_CIRCLE) {
    dead_zones.x *= angle_cos;  // cos(atan2(y, x))
    dead_zones.y *= angle_sin;  // sin(atan2(y, x))
}
```

This ensures the deadzone compensation works correctly at all angles, not just on
the cardinal axes.

### Advanced: Adaptive Deadzone Detection

Rather than a fixed deadzone value, we could:
1. Start with a low value (e.g., 0.05)
2. Gradually increase until we detect camera movement in-game
3. Set deadzone just above the detection threshold

This requires feedback from the game (visual or API), so it's a future enhancement.

### Verdict
**Current multiplicative approach is correct.** Adding GIMX's angular scaling would
improve diagonal movement precision. The deadzone value should be configurable
(default 0.10 is reasonable for most PS5 games).

---

## 8. Anti-Aliasing / Anti-Stepping for Stick Output

### The Problem
At low mouse speeds, the discrete mouse counts (1, 2, 3 pixels) create visible
"stepping" in the stick output. The stick jumps between positions rather than moving
smoothly.

### Technique 1: Subpixel Remainder Tracking (GIMX uses this)
Track the fractional part of the conversion that was lost to integer truncation:
```c
// GIMX approach:
remainder = raw_input - inverse_of_output(actual_output)
// Next frame: add remainder to new input
next_input = new_raw + remainder
```

This distributes sub-count precision across frames. GIMX allows up to 256 subpositions.

### Technique 2: Temporal Dithering
Instead of outputting the same stick value every frame, alternate between neighboring
values to achieve an effective intermediate position:
```
target = 0.37 (but stick resolution is 1/128 = 0.0078 steps)
frame 1: output 47/128 = 0.3672
frame 2: output 48/128 = 0.375
frame 3: output 47/128 = 0.3672
// effective average ≈ 0.37
```

### Technique 3: Time-Based Interpolation
Instead of jumping to target, interpolate over multiple frames:
```
output = lerp(previous_output, target, smoothing_factor)
```

This is essentially what EMA smoothing does.

### Technique 4: Motion Buffering (GIMX Filter)
Accumulate multiple mouse samples and weight them:
```c
// GIMX weighted buffer averaging
for (j = 0; j < buffer_size; j++) {
    k = (current_index - j + MAX_BUFFERSIZE) % MAX_BUFFERSIZE;
    smoothed += buffer[k] * weight;
    total_weight += weight;
    weight *= filter_coefficient;    // exponential decay for older samples
}
smoothed /= total_weight;
```

`buffer_size` controls how many samples are averaged (more = smoother, more lag).
`filter` controls the weight decay (lower = older samples contribute less).

### Verdict
**Combine subpixel remainder tracking + adaptive EMA smoothing.** The current
fast_stick.c already does adaptive smoothing (alpha varies with speed). Adding proper
remainder tracking like GIMX would improve precision at very low speeds.

---

## 9. Predictive Algorithms

### Goal
Reduce perceived latency by estimating where the mouse will be 1-2 frames in the future.

### Approach 1: Linear Extrapolation
```
predicted_x = current_x + velocity_x * lookahead_frames
predicted_y = current_y + velocity_y * lookahead_frames
```
Simple but causes overshoot on direction changes (flick shots will overswing).

### Approach 2: Kalman Filter Prediction
Use the Kalman predict step without a measurement update to get a future estimate:
```python
# Predict 1 frame ahead
x_future = A @ x_current  # state transition only
# Use x_future for output but x_current for internal state
```
Better than linear extrapolation because the Kalman gain naturally reduces prediction
confidence over time.

### Approach 3: Double EMA (DEMA) Trend Estimation
```
trend = alpha * (ema1 - prev_ema1) + (1-alpha) * prev_trend
predicted = ema1 + trend * lookahead
```
Lightweight alternative to Kalman that captures acceleration/deceleration trends.

### Approach 4: Jerk-Limited Prediction
Instead of predicting position, predict whether the user is accelerating or decelerating
and adjust the output accordingly:
```
if acceleration is positive (speeding up):
    bias output slightly ahead (reduces perceived lag)
elif acceleration is negative (stopping):
    begin return-to-center early (reduces perceived stop lag)
```

### Approach 5: Neural Network / ML
Train a small model on mouse movement patterns. Completely impractical for a
microcontroller but interesting for a desktop-based solution.

### Verdict
**Linear extrapolation with a small lookahead (0.5-1 frame) is the pragmatic choice.**
Anything more aggressive causes overshoot that's worse than the latency it saves. The
1-Euro filter (see below) achieves a similar effect through its speed-dependent cutoff.

---

## 10. Frame-Rate Independent Smoothing

### The Problem
Mouse events arrive at variable intervals (USB polling at 125Hz, 250Hz, 500Hz, or
1000Hz, with jitter). Our output loop runs at 125Hz. Smoothing must produce consistent
results regardless of timing variations.

### The Wrong Way
```python
# BAD: alpha is frame-dependent
output = 0.8 * target + 0.2 * output
# At 60fps this is different from at 120fps!
```

### The Right Way: Exponential Decay with Delta Time
```python
# CORRECT: frame-rate independent
alpha = 1 - pow(remaining_fraction, delta_time)
output = alpha * target + (1 - alpha) * output

# Or equivalently:
output = lerp(target, output, exp2(-rate * delta_time))
```

Where:
- `remaining_fraction` (0 < f < 1): what fraction remains after 1 second
  - f = 0.25 means 75% of the gap is closed per second
- `rate`: convergence speed (rate = -log2(remaining_fraction))
- `delta_time`: time since last update in seconds

### Converting Existing Alpha to Frame-Independent

If you have `alpha = 0.85` at 125Hz:
```
rate = -fps * log2(1 - alpha)
rate = -125 * log2(0.15)
rate = -125 * (-2.737)
rate = 342.1
```

Then the frame-independent alpha for any dt:
```
alpha_corrected = 1 - exp2(-342.1 * dt)
```

### The Gaffer on Games Approach (Decoupled Simulation)

For maximum consistency:
1. Accumulate real time in a buffer
2. Process physics/input in fixed timesteps (e.g., 8ms)
3. Consume from buffer until < one timestep remains
4. Interpolate output between last two states using remaining time

```python
accumulator += real_delta_time
while accumulator >= FIXED_DT:
    prev_state = current_state
    process_input(FIXED_DT)
    accumulator -= FIXED_DT

# Interpolate for smooth output
alpha = accumulator / FIXED_DT
output = lerp(prev_state, current_state, alpha)
```

### Verdict
**Use exp2-based smoothing for the EMA, and consider a fixed-timestep accumulator
for the main processing loop.** The current implementation doesn't account for variable
delta time in its smoothing, which means behavior changes if the polling rate drifts.

---

## BONUS: The 1-Euro Filter (Recommended Primary Filter)

### Why It's Perfect for This Use Case

The 1-Euro filter is an **adaptive low-pass filter** specifically designed for interactive
input. It was published at CHI 2012 (top HCI conference) and is used in Chrome, Unreal
Engine, and Vicon motion capture.

The key insight: **When moving slowly, filter aggressively (reduce jitter). When moving
fast, filter minimally (reduce lag).**

### Algorithm

```
fc(t) = fc_min + beta * |velocity(t)|     // adaptive cutoff frequency
alpha(t) = tau / (tau + dt)                 // where tau = 1 / (2*pi*fc(t))
output(t) = alpha * input + (1-alpha) * output(t-1)
```

Two internal EMA filters:
1. First EMA on the raw input to estimate velocity (with cutoff = d_cutoff, typically 1Hz)
2. Second EMA on the position with the speed-adaptive cutoff

### Parameters

| Parameter | Effect | Typical Range |
|-----------|--------|---------------|
| `fc_min` | Jitter reduction at slow speed | 0.5 - 5.0 Hz |
| `beta` | Lag reduction at high speed | 0.0001 - 0.01 |
| `d_cutoff` | Velocity estimation smoothing | 1.0 Hz |

### Tuning Procedure
1. Set beta = 0, fc_min = 1.0
2. Move mouse slowly -- decrease fc_min until jitter is acceptable
3. Move mouse fast -- increase beta until lag is acceptable
4. These two adjustments are independent

### C Implementation Sketch

```c
typedef struct {
    double min_cutoff;
    double beta;
    double d_cutoff;
    double x_prev;
    double dx_prev;
    double t_prev;
    int initialized;
} OneEuroFilter;

double one_euro_alpha(double cutoff, double dt) {
    double tau = 1.0 / (2.0 * M_PI * cutoff);
    return 1.0 / (1.0 + tau / dt);
}

double one_euro_filter(OneEuroFilter *f, double t, double x) {
    if (!f->initialized) {
        f->x_prev = x;
        f->dx_prev = 0;
        f->t_prev = t;
        f->initialized = 1;
        return x;
    }

    double dt = t - f->t_prev;
    if (dt <= 0) dt = 1.0 / 125.0;  // fallback

    // Estimate velocity
    double dx = (x - f->x_prev) / dt;
    double alpha_d = one_euro_alpha(f->d_cutoff, dt);
    double dx_hat = alpha_d * dx + (1.0 - alpha_d) * f->dx_prev;

    // Adaptive cutoff
    double cutoff = f->min_cutoff + f->beta * fabs(dx_hat);
    double alpha = one_euro_alpha(cutoff, dt);

    // Filter position
    double x_hat = alpha * x + (1.0 - alpha) * f->x_prev;

    f->x_prev = x_hat;
    f->dx_prev = dx_hat;
    f->t_prev = t;

    return x_hat;
}
```

### Why It Beats Other Approaches

| vs | 1-Euro Advantage |
|----|-----------------|
| Fixed EMA | Adaptive -- smooth when slow, responsive when fast |
| Butterworth | No fixed cutoff, adapts to input |
| Kalman | Much simpler, no matrix math, similar results for our case |
| Double EMA | No overshoot, cleaner behavior |

---

## GIMX Source Code Analysis Summary

### Key Architecture (from `core/config.c`)

GIMX's mouse processing pipeline:
1. **Buffer accumulation**: Stores N recent mouse samples
2. **Weighted averaging**: Exponentially decaying weights on buffer
3. **Polar decomposition**: Convert to magnitude + angle
4. **Power curve**: `z = multiplier * |velocity|^exponent`
5. **Deadzone offset**: `output = deadzone + z` (aiming mode)
6. **Circular compensation**: Scale deadzone by cos/sin of angle
7. **Subpixel remainder**: Track fractional movement across frames
8. **Frequency scaling**: `val *= frequency_scale` compensates for polling rate

### GIMX Configuration Parameters

| Parameter | Purpose | Typical Value |
|-----------|---------|---------------|
| `multiplier` | Sensitivity scaling | 1.0 - 20.0 |
| `exponent` | Acceleration curve shape | 1.0 - 2.0 |
| `dead_zone` | Game deadzone compensation | 0 - 64 (axis units) |
| `buffer_size` | Motion averaging window | 1 - 16 |
| `filter` | Weight decay for buffer | 0.0 - 1.0 |
| `shape` | Deadzone shape (circle/rect) | circle |

---

## PS5 DualSense HID Report Format

Relevant for understanding output constraints:

- **Stick axes**: 8-bit unsigned (0x00-0xFF), center at 0x80 (128)
- **Range**: 0-255 per axis, mapped to -1.0 to +1.0 in games
- **Resolution**: 256 discrete positions per axis (128 per direction)
- **USB Report 0x01**: Bytes 0-3 = LX, LY, RX, RY
- **BT Report 0x31**: Bytes 1-4 = LX, LY, RX, RY (after report ID)
- **Update rate**: Games typically read at 60-120Hz

With 128 positions per direction, the minimum step size is ~0.78%. This is where
anti-aliasing/temporal dithering becomes important for fine aim.

---

## Recommended Architecture for fast_stick.c v3

Based on all research, here's the optimal pipeline:

```
Mouse Delta (dx, dy)
       |
  [1] Add subpixel remainder from previous frame
       |
  [2] 1-Euro Filter (per-axis, adaptive smoothing)
       |  - Smooth at low speed, responsive at high speed
       |  - Frame-rate independent via dt parameter
       |
  [3] Polar conversion: magnitude + angle
       |
  [4] Response curve (sigmoid k=-0.3 or power^1.3)
       |  - Maps velocity to stick magnitude [0, 1]
       |
  [5] Circular deadzone compensation
       |  - output_mag = deadzone + curved_mag * (1 - deadzone)
       |  - Scale deadzone by cos/sin of angle (GIMX style)
       |
  [6] Convert back to Cartesian
       |  - x = magnitude * cos(angle)
       |  - y = magnitude * sin(angle)
       |
  [7] Circular clamp (ensure x^2+y^2 <= 1)
       |
  [8] Compute and store subpixel remainder
       |
  [9] On mouse stop: exponential decay to center
       |
  Output (rx, ry) in [-1.0, 1.0]
```

### Key Improvements Over Current fast_stick.c v2

1. **Replace fixed adaptive EMA with 1-Euro filter** -- better jitter/lag tradeoff
2. **Add frame-rate independent dt** -- pass actual timestamps, not assume fixed rate
3. **Add GIMX-style angular deadzone scaling** -- better diagonal precision
4. **Proper subpixel remainder tracking** -- more precise at very low speeds
5. **Configurable response curve** -- expose sigmoid k or power exponent via parameters
6. **Consider fixed-timestep accumulator** -- for consistent behavior across polling rates

---

## References

- GIMX source code: https://github.com/matlo/GIMX (GPLv3)
  - Key files: `core/config.c`, `core/calibration.c`
- 1-Euro Filter paper: Casiez, Roussel, Vogel (CHI 2012)
  - https://gery.casiez.net/1euro/
- JibbSmart GamepadMotionHelpers: https://github.com/JibbSmart/GamepadMotionHelpers
  - Frame-rate independent lerp: `exp2(-rate * deltaTime)`
- Frame-rate independent smoothing: `lerp(target, value, exp2(-rate * dt))`
  - Rate conversion: `rate = -fps * log2(1 - alpha)`
- Gaffer on Games "Fix Your Timestep": https://gafferongames.com/post/fix_your_timestep/
- DualSense HID format: 8-bit axes (0-255), center 128
- Dino Dini's Tunable Sigmoid: `(x - k*x) / (k - 2*k*|x| + 1)`
