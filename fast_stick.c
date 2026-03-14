/*
 * fast_stick.c v3.2 - Power Curve + Angular Deadzone + Adaptive EMA
 *
 * Combines proven techniques:
 * - GIMX power curve (exponent 0.39) instead of sigmoid
 * - GIMX angular deadzone (circular, direction-aware)
 * - v2 adaptive EMA smoothing (worked well, kept)
 * - Frame-rate independent decay
 *
 * Build: gcc -shared -O3 -o fast_stick.so -fPIC fast_stick.c -lm
 */

#include <math.h>
#include <time.h>

/* ─── State ─── */
static double remainder_x = 0.0;
static double remainder_y = 0.0;
static double out_x = 0.0;
static double out_y = 0.0;
static struct timespec last_move_time;
static int has_moved = 0;

/* ─── Parameters ─── */
static double sensitivity = 5.0;
static double multiplier = 0.3;
static double deadzone = 0.07;
static double exponent = 0.39;     // GIMX: 0.39 cancels most game acceleration
static double base_alpha = 0.85;
static double hold_ms = 6.0;

static double get_time_ms(void) {
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    return now.tv_sec * 1000.0 + now.tv_nsec / 1000000.0;
}

void fast_stick_set_params(double sens, double mult, double dz,
                           double exp_val, double a, double hold) {
    sensitivity = sens;
    multiplier = mult;
    deadzone = dz;
    if (exp_val > 0.01 && exp_val < 2.0) exponent = exp_val;
    base_alpha = a;
    hold_ms = hold;
}

void fast_stick_reset(void) {
    remainder_x = remainder_y = 0.0;
    out_x = out_y = 0.0;
    has_moved = 0;
}

void fast_stick_update(int raw_dx, int raw_dy,
                       double *result_x, double *result_y) {

    if (raw_dx != 0 || raw_dy != 0) {
        clock_gettime(CLOCK_MONOTONIC, &last_move_time);
        has_moved = 1;

        // 1. Sensitivity + subpixel remainder
        double mx = raw_dx * sensitivity + remainder_x;
        double my = raw_dy * sensitivity + remainder_y;

        // 2. Polar decomposition
        double magnitude = sqrt(mx * mx + my * my);
        if (magnitude < 0.001) {
            *result_x = out_x;
            *result_y = out_y;
            return;
        }

        // Angular components (GIMX circular deadzone)
        double abs_mx = fabs(mx);
        double abs_my = fabs(my);
        double angle_cos = abs_mx / magnitude;
        double angle_sin = abs_my / magnitude;

        // 3. Scale and normalize to [0, 1]
        double scaled_mag = magnitude * multiplier;
        double norm_mag = fmin(scaled_mag / 128.0, 1.0);

        // 4. Power curve (GIMX: |x|^exponent)
        //    exponent < 1 → more precision at low speeds
        //    0.39 ≈ counteracts most FPS games' internal acceleration
        double curved_mag = pow(norm_mag, exponent);

        // 5. Angular deadzone compensation (GIMX circular)
        //    Distributes deadzone per-axis by input angle
        //    → consistent deadzone crossing in all directions
        double dz_x = deadzone * angle_cos;
        double dz_y = deadzone * angle_sin;

        double sign_x = (mx >= 0) ? 1.0 : -1.0;
        double sign_y = (my >= 0) ? 1.0 : -1.0;

        double target_x = sign_x * fmin(dz_x + curved_mag * (1.0 - deadzone) * angle_cos, 1.0);
        double target_y = sign_y * fmin(dz_y + curved_mag * (1.0 - deadzone) * angle_sin, 1.0);

        // 6. Adaptive smoothing: slow = more smooth, fast = less smooth
        double speed_factor = fmin(magnitude / 20.0, 1.0);
        double adaptive_alpha = 0.50 + 0.45 * speed_factor;  // 0.50 - 0.95

        out_x = adaptive_alpha * target_x + (1.0 - adaptive_alpha) * out_x;
        out_y = adaptive_alpha * target_y + (1.0 - adaptive_alpha) * out_y;

        // 7. Subpixel remainder
        double used_x = raw_dx * sensitivity;
        double used_y = raw_dy * sensitivity;
        remainder_x = mx - used_x;
        remainder_y = my - used_y;

    } else if (has_moved) {
        // Mouse stopped — frame-rate independent decay
        double now = get_time_ms();
        double last = last_move_time.tv_sec * 1000.0 +
                      last_move_time.tv_nsec / 1000000.0;
        double elapsed = now - last;

        if (elapsed < hold_ms) {
            // Hold last value
        } else {
            double decay_dt = (elapsed - hold_ms) / 1000.0;
            double decay = exp2(-40.0 * decay_dt);
            out_x *= decay;
            out_y *= decay;

            if (fabs(out_x) < 0.003 && fabs(out_y) < 0.003) {
                out_x = 0.0;
                out_y = 0.0;
                remainder_x = 0.0;
                remainder_y = 0.0;
            }
        }
    }

    *result_x = out_x;
    *result_y = out_y;
}
