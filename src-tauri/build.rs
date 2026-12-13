fn main() {
    // Keep native small icons identical to the hand-sized executable frames.
    // The full word on a 256px image disappears when Windows reduces it to 16px.
    let out = std::path::PathBuf::from(std::env::var_os("OUT_DIR").unwrap());
    for channel in ["alpha", "beta"] {
        let path = format!("icons-{channel}/icon.ico");
        println!("cargo:rerun-if-changed={path}");
        let icon = ico::IconDir::read(std::fs::File::open(path).unwrap()).unwrap();
        for size in [16, 24, 32] {
            let frame = icon.entries().iter()
                .find(|f| f.width() == size && f.height() == size)
                .expect("missing small channel icon").decode().unwrap();
            std::fs::write(out.join(format!("{channel}-{size}.rgba")), frame.rgba_data()).unwrap();
        }
    }
    tauri_build::build()
}
