// GridLock HPC Fixture: Rust Cargo Build Script (hpc/rust/build.rs)
// Compiles src/mpi_shim.c into libmpi_shim.a using mpicc when `--features mpi`
// is active and forwards Open MPI / MPICH library search paths and rpath flags.
use std::env;
use std::path::PathBuf;
use std::process::Command;

fn main() {
    println!("cargo:rerun-if-changed=src/mpi_shim.c");
    if env::var("CARGO_FEATURE_MPI").is_err() {
        return;
    }

    let out_dir = PathBuf::from(env::var("OUT_DIR").expect("OUT_DIR not set"));
    let obj_path = out_dir.join("mpi_shim.o");
    let lib_path = out_dir.join("libmpi_shim.a");

    let status = Command::new("mpicc")
        .args(["-g", "-O0", "-fPIC", "-c", "src/mpi_shim.c", "-o"])
        .arg(&obj_path)
        .status()
        .expect("Failed to execute mpicc");
    assert!(status.success(), "mpicc failed to compile src/mpi_shim.c");

    let ar_status = Command::new("ar")
        .args(["rcs"])
        .arg(&lib_path)
        .arg(&obj_path)
        .status()
        .expect("Failed to execute ar");
    assert!(ar_status.success(), "ar failed to create libmpi_shim.a");

    println!("cargo:rustc-link-search=native={}", out_dir.display());
    println!("cargo:rustc-link-lib=static=mpi_shim");

    // Query mpicc for MPI library search paths and link libraries (OpenMPI or MPICH)
    let link_output = Command::new("mpicc")
        .arg("--showme:link")
        .output()
        .or_else(|_| Command::new("mpicc").arg("-show").output())
        .expect("Failed to query mpicc link flags");

    if link_output.status.success() {
        let stdout = String::from_utf8_lossy(&link_output.stdout);
        for token in stdout.split_whitespace() {
            if let Some(dir) = token.strip_prefix("-L") {
                if !dir.is_empty() {
                    println!("cargo:rustc-link-search=native={}", dir);
                    println!("cargo:rustc-link-arg=-Wl,-rpath,{}", dir);
                }
            } else if let Some(lib) = token.strip_prefix("-l") {
                if !lib.is_empty() {
                    println!("cargo:rustc-link-lib={}", lib);
                }
            }
        }
    } else {
        println!("cargo:rustc-link-lib=mpi");
    }
}
