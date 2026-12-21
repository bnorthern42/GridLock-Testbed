// GridLock Fixture: Odin Base Target (odin_demo)
// Exercises: debug-built Odin structs, slices, procedures, and loop breakpoint inspection.
// Flags: none. Expected exit: 0.
package main

import "core:fmt"

// Value-type record stored contiguously in a fixed array / slice
Particle :: struct {
    id: int,
    x:  f64,
    v:  f64,
}

// Advances all particles by dt and returns total kinetic energy (0.5 * v^2)
advance_particles :: proc(items: []Particle, dt: f64) -> f64 {
    energy := 0.0
    for &p in items {
        p.x += p.v * dt
        energy += 0.5 * p.v * p.v
    }
    return energy
}

main :: proc() {
    particles := [4]Particle{
        {id = 0, x = 0.0, v = 1.0},
        {id = 1, x = 1.0, v = 2.0},
        {id = 2, x = 2.0, v = 3.0},
        {id = 3, x = 3.0, v = 4.0},
    }

    total_energy := 0.0
    for step in 1..=5 {
        total_energy = advance_particles(particles[:], 0.25)
        // CHECKPOINT: odin_loop_step (step=1..5, total_energy=15.0)
        _ = step
    }

    fmt.printf("odin_demo: total_energy=%.2f last_x=%.2f\n", total_energy, particles[3].x)
}
