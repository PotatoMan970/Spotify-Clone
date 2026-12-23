mod catalogue;
mod crypto;
mod error;
mod jams;
mod json;
mod models;
mod server;
mod store;

use std::env;
use std::path::PathBuf;
use std::process::ExitCode;

fn print_help() {
    println!("Musify - a Spotify-style player with YouTube Music as the catalogue");
    println!();
    println!("Usage:");
    println!("  musify [--host ADDR] [--port PORT] [--data-dir DIR] [--static-dir DIR]");
    println!("  musify --version");
    println!("  musify --help");
    println!();
    println!("Options:");
    println!("  --host ADDR        address to listen on (default: 127.0.0.1; use 0.0.0.0 for phones)");
    println!("  --port PORT        port to listen on (default: 8123)");
    println!("  --data-dir DIR     where accounts, sessions and state are kept (default: ./data)");
    println!("  --static-dir DIR   folder with the web UI (default: ./musify/static)");
    println!("  --version          print the version and exit");
    println!("  --help             print this help and exit");
    println!();
    println!("Environment: MUSIFY_HOST, MUSIFY_PORT (or PORT), MUSIFY_DATA_DIR.");
}

fn env_default(name: &str) -> Option<String> {
    env::var(name).ok().filter(|value| !value.trim().is_empty())
}

fn main() -> ExitCode {
    let mut host = env_default("MUSIFY_HOST").unwrap_or_else(|| "127.0.0.1".to_string());
    let mut port = env_default("MUSIFY_PORT").or_else(|| env_default("PORT")).and_then(|value| value.parse::<u16>().ok()).unwrap_or(8123);
    let mut data_dir = env_default("MUSIFY_DATA_DIR").map(PathBuf::from).unwrap_or_else(|| PathBuf::from("data"));
    let mut static_dir: Option<PathBuf> = None;

    let args: Vec<String> = env::args().skip(1).collect();
    let mut index = 0;
    while index < args.len() {
        let arg = args[index].as_str();
        match arg {
            "--help" | "-h" => {
                print_help();
                return ExitCode::SUCCESS;
            }
            "--version" | "-V" => {
                println!("musify {}", server::VERSION);
                return ExitCode::SUCCESS;
            }
            "--host" => {
                index += 1;
                match args.get(index) {
                    Some(value) => host = value.clone(),
                    None => {
                        eprintln!("--host needs a value");
                        return ExitCode::from(2);
                    }
                }
            }
            "--port" => {
                index += 1;
                match args.get(index).and_then(|value| value.parse::<u16>().ok()) {
                    Some(value) => port = value,
                    None => {
                        eprintln!("--port needs a number from 0 to 65535");
                        return ExitCode::from(2);
                    }
                }
            }
            "--data-dir" => {
                index += 1;
                match args.get(index) {
                    Some(value) => data_dir = PathBuf::from(value),
                    None => {
                        eprintln!("--data-dir needs a value");
                        return ExitCode::from(2);
                    }
                }
            }
            "--static-dir" => {
                index += 1;
                match args.get(index) {
                    Some(value) => static_dir = Some(PathBuf::from(value)),
                    None => {
                        eprintln!("--static-dir needs a value");
                        return ExitCode::from(2);
                    }
                }
            }
            other => {
                eprintln!("unknown argument: {}", other);
                eprintln!("run `musify --help` for usage");
                return ExitCode::from(2);
            }
        }
        index += 1;
    }

    let static_dir = match static_dir {
        Some(path) => path,
        None => {
            let local = PathBuf::from("musify/static");
            if local.is_dir() {
                local
            } else if let Ok(exe) = env::current_exe() {
                let beside = exe.parent().map(|dir| dir.join("musify/static")).unwrap_or_else(|| local.clone());
                if beside.is_dir() { beside } else { local }
            } else {
                local
            }
        }
    };
    if !static_dir.is_dir() {
        eprintln!("Static UI folder not found: {}. Run from the project folder or pass --static-dir.", static_dir.display());
        return ExitCode::from(1);
    }
    if !data_dir.is_absolute() && !data_dir.exists() {
        if let Ok(exe) = env::current_exe() {
            if let Some(dir) = exe.parent() {
                let beside = dir.join(&data_dir);
                if beside.exists() {
                    data_dir = beside;
                }
            }
        }
    }

    match server::serve(&host, port, static_dir, data_dir) {
        Ok(()) => ExitCode::SUCCESS,
        Err(message) => {
            eprintln!("Could not start Musify: {}", message);
            ExitCode::from(1)
        }
    }
}
