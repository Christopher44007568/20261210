package com.example.stream;

import java.io.IOException;
import java.io.Serializable;
import java.util.List;
import java.util.Optional;

@Marker(value = "class-marker", times = 3)
public class RichExample implements Serializable, Comparable<RichExample> {
    public static final long MAGIC = 0x123456789ABCDEF0L;
    private static final double RATIO = 0.25D;

    @Marker(value = "field-marker")
    private String name;
    public int[] counts;
    public List<String> labels;

    public RichExample() {
    }

    public RichExample(String name) {
        this.name = name;
    }

    @Marker(value = "greet", times = 2)
    public String greet(String who, int times) {
        StringBuilder builder = new StringBuilder("hello ");
        builder.append(who);
        builder.append(times);
        return builder.toString();
    }

    public int sum(int[] values) {
        int total = 0;
        for (int i = 0; i < values.length; i++) {
            total += values[i];
        }
        return total;
    }

    public void checked() throws IOException {
        throw new IOException("boom");
    }

    public Optional<String> describe() {
        return Optional.ofNullable(name);
    }

    @Override
    public int compareTo(RichExample other) {
        return name.compareTo(other.name);
    }

    public static void main(String[] args) {
        RichExample example = new RichExample("ok");
        System.out.println(example.greet(args[0], args.length));
    }
}
