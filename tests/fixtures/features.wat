;; Optional proposal coverage used by differential tests.
;; Compile with: wat2wasm --enable-all --debug-names features.wat -o features.wasm
(module
  (memory $mem 1)
  (memory $second 1)
  (memory $shared 1 2 shared)
  (tag $error (param i32))

  (func $simd_const (result v128)
    v128.const i32x4 1 2 3 4)

  (func $simd_add (result v128)
    v128.const i32x4 1 2 3 4
    v128.const i32x4 5 6 7 8
    i32x4.add)

  (func $simd_load (result v128)
    i32.const 0
    v128.load)

  (func $atomic_load (result i32)
    i32.const 0
    i32.atomic.load)

  (func $atomic_fence
    atomic.fence)

  (func $multi_memory_copy
    i32.const 0
    i32.const 0
    i32.const 1
    memory.copy $mem $second)

  (func $throw_error
    i32.const 7
    throw $error)

  (export "simd_const" (func $simd_const))
  (export "simd_add" (func $simd_add))
  (export "simd_load" (func $simd_load))
  (export "atomic_load" (func $atomic_load))
  (export "atomic_fence" (func $atomic_fence))
  (export "multi_memory_copy" (func $multi_memory_copy))
  (export "throw_error" (func $throw_error))
  (export "memory0" (memory $mem))
  (export "memory1" (memory $second))
  (export "shared_memory" (memory $shared))
)
