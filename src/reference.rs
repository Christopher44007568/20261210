use crate::core::Rect;

/// Independent straightforward accumulator used as the in-process oracle.
/// It deliberately visits every cell in the requested half-open rectangle.
pub fn naive_rect_sum<T>(data: &[T], cols: u32, rect: Rect) -> i128
where
    T: Copy + Into<i128>,
{
    let rect = rect.canonical_half_open();
    let mut total: i128 = 0;
    let cols = cols as usize;
    for row in rect.y0.max(0) as usize..rect.y1.max(0) as usize {
        let base = row * cols;
        for col in rect.x0.max(0) as usize..rect.x1.max(0) as usize {
            total += data[base + col].into();
        }
    }
    total
}

pub fn naive_batch<T>(data: &[T], cols: u32, rects: &[Rect]) -> Vec<i128>
where
    T: Copy + Into<i128>,
{
    rects
        .iter()
        .map(|rect| naive_rect_sum(data, cols, *rect))
        .collect()
}
