;; Deterministic rich fixture for wasmflow differential tests.
;; Compile with the repository script or: wat2wasm --debug-names rich.wat -o rich.wasm
(module
  (type $binop (func (param i32 i32) (result i32)))
  (type $unit (func))
  (type $reader (func (result i32)))

  (import "common" "log" (func $log (param i32)))
  (import "common" "clock" (func $clock (result i64)))
  (import "user" "uid" (global $uid i64))
  (import "catalog" "items" (table $it 4 funcref))

  (global $counter (mut i32) (i32.const 0))
  (table $tab 8 funcref)
  (memory $mem 2 4)

  (data $d1 (i32.const 0) "hello cross-package")
  (data $d2 "passive data bytes")
  (elem $e1 func $add $reader_func)
  (elem $e2 (i32.const 0) func $add)

  (func $add (type $binop)
    local.get 0
    local.get 1
    i32.add)

  (func $reader_func (type $reader)
    i32.const 7)

  (func $use_imports (type $unit)
    i32.const 123
    call $log
    call $clock
    drop
    global.get $uid
    drop
    global.get $counter
    i32.const 1
    i32.add
    global.set $counter)

  (func $memory_ops (type $reader)
    i32.const 1024
    i32.const 0x41
    i32.store offset=0
    i32.const 1024
    i32.load offset=0)

  (func $control_flow (type $reader)
    block $plain
      i32.const 1
      if
        nop
      else
        nop
      end
    end
    block $outer
      block $a
        block $b
          block $c
            i32.const 2
            br_table $c $b $a
          end
        end
      end
    end
    i32.const 42)

  (func $call_table (type $reader)
    i32.const 0
    call_indirect $tab (type $reader))

  (func $bulk_memory_tables (type $unit)
    i32.const 0
    i32.const 0
    i32.const 3
    memory.init $d1
    data.drop $d2

    i32.const 0
    i32.const 0
    i32.const 1
    memory.copy

    i32.const 0
    i32.const 65
    i32.const 1
    memory.fill

    i32.const 0
    i32.const 0
    i32.const 2
    table.init $tab $e1
    elem.drop $e1

    i32.const 0
    i32.const 0
    i32.const 2
    table.copy $tab $it

    ref.func $add
    i32.const 1
    table.grow $tab
    drop

    table.size $tab
    drop

    i32.const 0
    ref.func $add
    i32.const 1
    table.fill $tab)

  (func $tail_callee (type $reader) i32.const 11)
  (func $tail_caller (type $reader) return_call $tail_callee)

  (export "add" (func $add))
  (export "read" (func $reader_func))
  (export "use_imports" (func $use_imports))
  (export "memory_ops" (func $memory_ops))
  (export "control_flow" (func $control_flow))
  (export "call_table" (func $call_table))
  (export "bulk" (func $bulk_memory_tables))
  (export "tail" (func $tail_caller))
  (export "cross_log" (func $log))
  (export "memory" (memory $mem))
  (export "table" (table $tab))
  (export "imported_table" (table $it))
  (export "counter" (global $counter))

  (@custom "build.meta" "wasmflow-rich-fixture")
)
