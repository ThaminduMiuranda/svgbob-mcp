# Sample Architecture Doc

This file demonstrates `svgbob` and `bob` fenced code blocks.

```svgbob
+--------+      HTTP      +------------+
| Client | -------------> | svgbob-mcp |
+--------+                +------------+
                                |
                                v
                          +------------+
                          |   svgbob   |
                          +------------+
```

And a shorter `bob` block with a rounded box:

~~~bob
.---------.     .---------.
|  Input  | --> |   SVG   |
'---------'     '---------'
~~~
