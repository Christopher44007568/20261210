#include <pybind11/pybind11.h>
#include <pybind11/numpy.h>

#include <cstdint>
#include <vector>

#include "plan2rgb_kernel.h"

namespace py = pybind11;

namespace {

plan2rgb::ChannelOrder parse_order(const std::string& order, bool* has_alpha) {
    if (order == "RGB") {
        *has_alpha = false;
        return plan2rgb::ChannelOrder::RGB;
    }
    if (order == "BGR") {
        *has_alpha = false;
        return plan2rgb::ChannelOrder::BGR;
    }
    if (order == "RGBA") {
        *has_alpha = true;
        return plan2rgb::ChannelOrder::RGBA;
    }
    if (order == "BGRA") {
        *has_alpha = true;
        return plan2rgb::ChannelOrder::BGRA;
    }
    throw py::value_error(
        "order must be one of 'RGB', 'BGR', 'RGBA', 'BGRA'");
}

// Element size implied by a bit depth (uint8 for <=8 bits, uint16 otherwise).
int element_size(int bits) { return bits <= 8 ? 1 : 2; }

std::string dtype_format(int bits) {
    return bits <= 8 ? py::format_descriptor<std::uint8_t>::format()
                     : py::format_descriptor<std::uint16_t>::format();
}

py::buffer_info require_2d(py::object obj, const char* name, int elem_size,
                           const std::string& expected_format,
                           bool writable) {
    py::buffer buf;
    try {
        buf = py::cast<py::buffer>(obj);
    } catch (const py::cast_error&) {
        throw py::type_error(std::string(name) +
                             " must support the buffer protocol");
    }
    py::buffer_info info = buf.request(writable);
    if (info.format != expected_format) {
        throw py::type_error(std::string(name) +
                             " dtype does not match the declared bit depth");
    }
    if (info.ndim != 2) {
        throw py::value_error(std::string(name) + " must be a 2D buffer");
    }
    if (info.itemsize != elem_size) {
        throw py::type_error(std::string(name) + " has an unexpected item size");
    }
    // Zero-length numpy axes report zero strides; those are legal only when
    // the matching dimension is empty (checked again by the caller).
    if (info.strides[0] < 0 || info.strides[1] < 0) {
        throw py::value_error(std::string(name) +
                              " must have non-negative element strides");
    }
    return info;
}

py::array alloc_output(std::size_t height, std::size_t width, int channels,
                       int out_bits) {
    if (out_bits <= 8) {
        return py::array_t<std::uint8_t>(
            {static_cast<py::ssize_t>(height),
             static_cast<py::ssize_t>(width) * channels});
    }
    return py::array_t<std::uint16_t>(
        {static_cast<py::ssize_t>(height),
         static_cast<py::ssize_t>(width) * channels});
}

py::object planar_to_interleaved(py::object planes, py::object out,
                                 const std::string& order, int in_bits,
                                 int out_bits) {
    bool has_alpha = false;
    const plan2rgb::ChannelOrder channel_order =
        parse_order(order, &has_alpha);
    const int planes_count = has_alpha ? 4 : 3;
    const int channels = planes_count;

    if (in_bits < 1 || in_bits > 16 || out_bits < 1 || out_bits > 16) {
        throw py::value_error("bit depths must be within [1, 16]");
    }

    py::sequence seq;
    try {
        seq = py::cast<py::sequence>(planes);
    } catch (const py::cast_error&) {
        throw py::type_error("planes must be a sequence of 2D buffers");
    }
    if (static_cast<int>(py::len(seq)) != planes_count) {
        throw py::value_error(
            has_alpha ? "expected 4 planes (R, G, B, A)"
                      : "expected 3 planes (R, G, B)");
    }

    const int in_elem = element_size(in_bits);
    const int out_elem = element_size(out_bits);
    const std::string in_fmt = dtype_format(in_bits);
    const std::string out_fmt = dtype_format(out_bits);

    std::vector<py::buffer_info> infos;
    infos.reserve(planes_count);
    for (int i = 0; i < planes_count; ++i) {
        infos.push_back(
            require_2d(seq[i], "planes[i]", in_elem, in_fmt, false));
    }

    const py::ssize_t height = infos[0].shape[0];
    const py::ssize_t width = infos[0].shape[1];
    if (height < 0 || width < 0) {
        throw py::value_error("plane dimensions must be non-negative");
    }
    for (int i = 1; i < planes_count; ++i) {
        if (infos[i].shape[0] != height || infos[i].shape[1] != width) {
            throw py::value_error("all planes must share the same shape");
        }
    }

    // Empty image: still validate output shape, then return without touching
    // pixel memory.
    if (height == 0 || width == 0) {
        if (out.is_none()) {
            return alloc_output(static_cast<std::size_t>(height),
                                static_cast<std::size_t>(width), channels,
                                out_bits);
        }
        py::buffer_info oinfo =
            require_2d(out, "out", out_elem, out_fmt, true);
        const py::ssize_t expected_cols = width * channels;
        if (oinfo.shape[0] != height || oinfo.shape[1] != expected_cols) {
            throw py::value_error(
                "out shape must be (height, width * channels)");
        }
        return out;
    }

    py::buffer_info oinfo;
    py::array owned;
    if (out.is_none()) {
        owned = alloc_output(static_cast<std::size_t>(height),
                             static_cast<std::size_t>(width), channels,
                             out_bits);
        oinfo = owned.request();
    } else {
        oinfo = require_2d(out, "out", out_elem, out_fmt, true);
        const py::ssize_t expected_cols = width * channels;
        if (oinfo.shape[0] != height || oinfo.shape[1] != expected_cols) {
            throw py::value_error(
                "out shape must be (height, width * channels)");
        }
    }

    std::vector<plan2rgb::PlaneView> in_views(planes_count);
    for (int i = 0; i < planes_count; ++i) {
        in_views[i] = plan2rgb::PlaneView{
            static_cast<std::uint8_t*>(infos[i].ptr),
            infos[i].strides[0] / in_elem,
            infos[i].strides[1] / in_elem};
    }
    plan2rgb::PlaneView out_view{
        static_cast<std::uint8_t*>(oinfo.ptr),
        oinfo.strides[0] / out_elem, oinfo.strides[1] / out_elem};

    plan2rgb::KernelParams params{
        static_cast<std::size_t>(width),
        static_cast<std::size_t>(height),
        in_bits,
        out_bits,
        channel_order,
        has_alpha,
        in_views.data(),
        out_view};

    try {
        plan2rgb::run_planar_to_interleaved(params);
    } catch (const std::out_of_range& e) {
        throw py::value_error(e.what());
    } catch (const std::invalid_argument& e) {
        throw py::value_error(e.what());
    }

    if (out.is_none()) {
        return py::object(owned);
    }
    return out;
}

}  // namespace

PYBIND11_MODULE(_plan2rgb, m) {
    m.doc() = "Planar -> interleaved RGB conversion kernel";
    m.def("planar_to_interleaved", &planar_to_interleaved,
          py::arg("planes"), py::arg("out") = py::none(),
          py::arg("order") = "RGB", py::arg("in_bits") = 8,
          py::arg("out_bits") = 8,
          "Convert per-channel planes into an interleaved Hx(W*C) image.");
}
