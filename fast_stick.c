/*
 * fast_stick.c - High-performance mouse-to-stick conversion
 * Python C extension for minimal latency
 *
 * Build: gcc -shared -O3 -o fast_stick.so -fPIC fast_stick.c -lm
 */

#include <math.h>
#include <string.h>
#include <time.h>

// State
static double remainder_x = 0.0;
static double remainder_y = 0.0;
static double out_x = 0.0;
static double out_y = 0.0;
static struct timespec last_move_time;
static int has_moved = 0;

// Parameters (set from Python)
static double sensitivity = 3.0;
static double multiplier = 0.3;
static double deadzone = 0.10;
static double freq_scale = 1.4;
static double alpha = 0.85;
static double hold_ms = 15.0;

static double get_time_ms(void) {
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    return now.tv_sec * 1000.0 + now.tv_nsec / 1000000.0;
}

void fast_stick_set_params(double sens, double mult, double dz, double freq, double a, double hold) {
    sensitivity = sens;
    multiplier = mult;
    deadzone = dz;
    freq_scale = freq;
    alpha = a;
    hold_ms = hold;
}

void fast_stick_reset(void) {
    remainder_x = remainder_y = 0.0;
    out_x = out_y = 0.0;
    has_moved = 0;
}

void fast_stick_update(int raw_dx, int raw_dy, double *result_x, double *result_y) {
    if (raw_dx != 0 || raw_dy != 0) {
        clock_gettime(CLOCK_MONOTONIC, &last_move_time);
        has_moved = 1;

        // Sensitivity + remainder
        double mx = raw_dx * sensitivity + remainder_x;
        double my = raw_dy * sensitivity + remainder_y;

        // Polar decomposition
        double hyp = sqrt(mx * mx + my * my);
        if (hyp < 0.001) {
            *result_x = out_x;
            *result_y = out_y;
            return;
        }

        double cos_a = fabs(mx) / hyp;
        double sin_a = fabs(my) / hyp;

        // Frequency scaling + linear response
        double z = hyp * freq_scale;

        // Apply multiplier and direction
        double target_x = multiplier * copysign(z * cos_a, mx);
        double target_y = multiplier * copysign(z * sin_a, my);

        // Clamp + remainder
        double clamped_x = fmax(-128.0, fmin(128.0, target_x));
        double clamped_y = fmax(-128.0, fmin(128.0, target_y));
        remainder_x = (fabs(target_x) <= 128.0) ? (target_x - clamped_x) : 0.0;
        remainder_y = (fabs(target_y) <= 128.0) ? (target_y - clamped_y) : 0.0;

        // Normalize + deadzone
        double norm_x = clamped_x / 128.0;
        double norm_y = clamped_y / 128.0;

        if (fabs(norm_x) > 0.01)
            norm_x = copysign(fabs(norm_x) + deadzone, norm_x);
        if (fabs(norm_y) > 0.01)
            norm_y = copysign(fabs(norm_y) + deadzone, norm_y);

        norm_x = fmax(-1.0, fmin(1.0, norm_x));
        norm_y = fmax(-1.0, fmin(1.0, norm_y));

        // EMA smoothing
        out_x = alpha * norm_x + (1.0 - alpha) * out_x;
        out_y = alpha * norm_y + (1.0 - alpha) * out_y;

    } else if (has_moved) {
        // Mouse stopped - hold then decay
        double now = get_time_ms();
        double last = last_move_time.tv_sec * 1000.0 + last_move_time.tv_nsec / 1000000.0;
        double elapsed = now - last;

        if (elapsed < hold_ms) {
            // Hold last value
        } else if (elapsed < hold_ms * 2.0) {
            double factor = 1.0 - ((elapsed - hold_ms) / hold_ms);
            out_x *= factor;
            out_y *= factor;
        } else {
            out_x = 0.0;
            out_y = 0.0;
            remainder_x = 0.0;
            remainder_y = 0.0;
        }
    }

    *result_x = out_x;
    *result_y = out_y;
}
