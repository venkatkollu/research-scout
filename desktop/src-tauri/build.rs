fn main() {
    // The target triple tells us the exact name of the bundled backend binary.
    println!(
        "cargo:rustc-env=APP_TARGET={}",
        std::env::var("TARGET").expect("TARGET is always set by cargo")
    );
    tauri_build::build()
}
