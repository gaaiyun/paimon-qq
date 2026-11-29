/// Cursor position relative to the pet window, in logical pixels.
#[tauri::command]
pub fn get_cursor_pos(window: tauri::WebviewWindow) -> Result<(f64, f64), String> {
    let cursor = window
        .cursor_position()
        .map_err(|error| format!("cursor_position: {error}"))?;
    let window_position = window
        .outer_position()
        .map_err(|error| format!("outer_position: {error}"))?;
    let scale = window
        .scale_factor()
        .map_err(|error| format!("scale_factor: {error}"))?;
    Ok((
        (cursor.x - window_position.x as f64) / scale,
        (cursor.y - window_position.y as f64) / scale,
    ))
}
