//! Save slot filename parser matching `SaveLoadMenu` (`SaveData<N>`).

const SAVE_SLOT_MARKER: &str = "SaveData";

/// Extracts the numeric slot index from a `SaveData<N>` filename or path.
pub fn parse_save_slot_index(file_name_or_path: &str) -> Option<i32> {
    let trimmed = file_name_or_path.trim();
    if trimmed.is_empty() {
        return None;
    }

    let file_name = trimmed
        .rsplit(['/', '\\'])
        .next()
        .unwrap_or(trimmed);

    let marker_offset = file_name.rfind(SAVE_SLOT_MARKER)?;
    let suffix = &file_name[marker_offset + SAVE_SLOT_MARKER.len()..];

    let digits: String = suffix.chars().filter(|c| c.is_ascii_digit()).collect();
    if digits.is_empty() {
        return None;
    }

    digits.parse::<i32>().ok()
}

#[cfg(test)]
mod tests {
    use super::parse_save_slot_index;

    #[test]
    fn parses_valid_slot_names() {
        assert_eq!(parse_save_slot_index("/tmp/SaveData12.sav"), Some(12));
        assert_eq!(parse_save_slot_index("C:\\Saves\\SaveData0.json"), Some(0));
    }

    #[test]
    fn rejects_missing_marker_or_digits() {
        assert_eq!(parse_save_slot_index("SaveData.json"), None);
        assert_eq!(parse_save_slot_index("other_123.txt"), None);
        assert_eq!(parse_save_slot_index(""), None);
    }
}
