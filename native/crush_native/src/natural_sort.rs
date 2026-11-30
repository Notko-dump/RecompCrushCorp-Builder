//! Cross-platform natural string comparison matching Windows `StrCmpLogicalW`.

use std::cmp::Ordering;

/// Compares two UTF-8 strings with natural numeric run ordering.
pub fn natural_compare(left: &str, right: &str) -> Ordering {
    let left_bytes = left.as_bytes();
    let right_bytes = right.as_bytes();
    let mut i = 0usize;
    let mut j = 0usize;

    while i < left_bytes.len() && j < right_bytes.len() {
        if left_bytes[i].is_ascii_digit() && right_bytes[j].is_ascii_digit() {
            let ord = compare_digit_runs(left_bytes, &mut i, right_bytes, &mut j);
            if ord != Ordering::Equal {
                return ord;
            }
            continue;
        }

        let lhs = left_bytes[i].to_ascii_uppercase();
        let rhs = right_bytes[j].to_ascii_uppercase();
        let ord = lhs.cmp(&rhs);
        if ord != Ordering::Equal {
            return ord;
        }
        i += 1;
        j += 1;
    }

    (left_bytes.len() - i).cmp(&(right_bytes.len() - j))
}

fn compare_digit_runs(
    left: &[u8],
    left_index: &mut usize,
    right: &[u8],
    right_index: &mut usize,
) -> Ordering {
    let left_raw_start = *left_index;
    let right_raw_start = *right_index;

    while *left_index < left.len() && left[*left_index] == b'0' {
        *left_index += 1;
    }
    while *right_index < right.len() && right[*right_index] == b'0' {
        *right_index += 1;
    }

    let left_sig_start = *left_index;
    let right_sig_start = *right_index;

    while *left_index < left.len() && left[*left_index].is_ascii_digit() {
        *left_index += 1;
    }
    while *right_index < right.len() && right[*right_index].is_ascii_digit() {
        *right_index += 1;
    }

    let left_len = *left_index - left_sig_start;
    let right_len = *right_index - right_sig_start;
    let len_ord = left_len.cmp(&right_len);
    if len_ord != Ordering::Equal {
        return len_ord;
    }

    for k in 0..left_len {
        let ord = left[left_sig_start + k].cmp(&right[right_sig_start + k]);
        if ord != Ordering::Equal {
            return ord;
        }
    }

    (*left_index - left_raw_start).cmp(&(*right_index - right_raw_start))
}

#[cfg(test)]
mod tests {
    use super::natural_compare;
    use std::cmp::Ordering;

    #[test]
    fn sorts_numeric_runs_naturally() {
        let mut names = ["SaveData10.json", "SaveData2.json", "SaveData1.json", "SaveData0.json"];
        names.sort_by(|a, b| natural_compare(a, b));
        assert_eq!(
            names,
            ["SaveData0.json", "SaveData1.json", "SaveData2.json", "SaveData10.json"]
        );
    }

    #[test]
    fn handles_zero_padding_deterministically() {
        assert_eq!(natural_compare("slot_1", "slot_01"), Ordering::Less);
        assert_eq!(natural_compare("Slot_2", "slot_10"), Ordering::Less);
    }
}
