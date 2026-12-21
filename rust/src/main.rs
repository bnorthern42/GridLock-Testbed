#[derive(Debug, Clone)]
enum OpMode {
    Scale(f64),
    Offset(f64),
}

#[allow(dead_code)]
#[derive(Debug, Clone)]
struct Cell {
    id: usize,
    value: f64,
}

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
