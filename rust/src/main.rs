// GridLock Fixture: Rust Base Target (rust_demo)
// Exercises: structs, tagged enums (OpMode), iterators, and debug-profile DWARF inspection.
// Flags: none. Expected exit: 0.
#[derive(Debug, Clone)]
enum OpMode {
    Scale(f64),
    Offset(f64),
}

// Element record mutated in-place by apply_mode
#[allow(dead_code)]
#[derive(Debug, Clone)]
struct Cell {
    id: usize,
    value: f64,
}

// Applies the selected OpMode to every cell and returns the updated sum
fn apply_mode(cells: &mut [Cell], mode: &OpMode) -> f64 {
    for c in cells.iter_mut() {
        match mode {
            OpMode::Scale(factor) => c.value *= factor,
            OpMode::Offset(delta) => c.value += delta,
        }
    }
    cells.iter().map(|c| c.value).sum()
}

fn main() {
    let mut cells: Vec<Cell> = (1..=6)
        .map(|i| Cell {
            id: i,
            value: i as f64,
        })
        .collect();

    let modes = [OpMode::Scale(2.0), OpMode::Offset(1.5)];
    let mut checksum = 0.0;

    for mode in &modes {
        checksum = apply_mode(&mut cells, mode);
        // CHECKPOINT: rust_mode_step (after Scale: 42.0, after Offset: 51.0)
    }

    println!("rust_demo: cells={} checksum={:.2}", cells.len(), checksum);
}
