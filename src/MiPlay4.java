import javax.swing.*;
import javax.swing.plaf.basic.BasicScrollBarUI;
import java.awt.*;
import java.awt.event.*;
import java.awt.geom.*;
import java.awt.image.BufferedImage;
import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;
import java.util.List;
import java.util.concurrent.*;

/**
 * 澎湃妙播 —— 四台小米音箱 · 4.0 声道矩阵
 *
 * 界面按 Apple Human Interface Guidelines 的排版与层级重做：
 *  · 8pt 网格、24pt 外边距、20/15/13/11 的字号层级
 *  · 白卡片 + 极细分隔线，不用渐变、不用硬边框、不用投影
 *  · 系统色：label / secondaryLabel / separator / systemBlue / systemGreen
 *  · 一个主操作（开始播放），其余降级为次要按钮
 */
public class MiPlay4 {

    // ---------- Apple 系统浅色调色板 ----------
    static final Color BG      = new Color(0xF5F5F7);   // systemGroupedBackground
    static final Color CARD    = new Color(0xFFFFFF);
    static final Color SEP     = new Color(0xE3E3E8);   // separator
    static final Color FILL    = new Color(0xF0F0F3);   // segmented / chip 底
    static final Color LABEL   = new Color(0x1D1D1F);
    static final Color LABEL2  = new Color(0x6E6E73);   // secondaryLabel
    static final Color LABEL3  = new Color(0xA6A6AB);   // tertiaryLabel
    static final Color ACCENT  = new Color(0x0071E3);   // systemBlue
    static final Color ACCENT2 = new Color(0x0077ED);
    static final Color GREEN   = new Color(0x34C759);
    static final Color ORANGE  = new Color(0xFF9F0A);
    static final Color REDC    = new Color(0xFF3B30);

    static Font F(int sz, boolean bold) {
        return new Font("Microsoft YaHei UI", bold ? Font.BOLD : Font.PLAIN, sz);
    }

    // ---------- 安装目录 ----------
    static String resolveHome() {
        String p = System.getProperty("miplay.home");
        if (p != null && !p.isEmpty()) return p;
        try {
            java.io.File jar = new java.io.File(MiPlay4.class.getProtectionDomain()
                    .getCodeSource().getLocation().toURI());
            java.io.File appDir = jar.getParentFile();
            if (appDir != null && appDir.getParentFile() != null) return appDir.getParentFile().getAbsolutePath();
        } catch (Exception ignored) {}
        return "C:\\Users\\Public\\Documents\\pengpai-miaobo";
    }
    static final String HOME = resolveHome();
    static final String HOOK = new java.io.File(HOME, "engine").isDirectory()
            ? new java.io.File(HOME, "engine").getAbsolutePath()
            : "C:\\Users\\Public\\Documents\\pengpai-miaobo";

    static String resolvePy() {
        java.io.File local = new java.io.File(HOME, "python\\python.exe");
        if (local.isFile()) return local.getAbsolutePath();
        try {
            java.io.File cfg = new java.io.File(HOOK, "python_path.txt");
            if (cfg.isFile()) {
                String s = new String(Files.readAllBytes(cfg.toPath()), StandardCharsets.UTF_8).trim();
                if (!s.isEmpty() && new java.io.File(s).isFile()) return s;
            }
        } catch (Exception ignored) {}
        String std = "C:\\Python312\\python.exe";
        return new java.io.File(std).isFile() ? std : "python";
    }
    static final String PY = resolvePy();

    static final String[] CH_NAMES = {"FL 前左", "FR 前右", "RL 后左", "RR 后右"};
    static final String[] CH_SHORT = {"FL", "FR", "RL", "RR"};

    static void utf8Env(ProcessBuilder pb) {
        pb.environment().put("PYTHONIOENCODING", "utf-8");
        pb.environment().put("PYTHONUTF8", "1");
        pb.environment().put("PYTHONUNBUFFERED", "1");
    }

    public static void main(String[] a) {
        try { UIManager.setLookAndFeel(UIManager.getSystemLookAndFeelClassName()); } catch (Exception ignored) {}
        SwingUtilities.invokeLater(() -> new App().setVisible(true));
    }

    // ---------- 绘图小工具 ----------
    static void rr(Graphics2D g, int x, int y, int w, int h, int r, Color c) {
        g.setColor(c);
        g.fillRoundRect(x, y, w, h, r, r);
    }
    static Color alpha(Color c, int a) { return new Color(c.getRed(), c.getGreen(), c.getBlue(), a); }
    static void hint(Graphics2D g) {
        g.setRenderingHint(RenderingHints.KEY_ANTIALIASING, RenderingHints.VALUE_ANTIALIAS_ON);
        g.setRenderingHint(RenderingHints.KEY_TEXT_ANTIALIASING, RenderingHints.VALUE_TEXT_ANTIALIAS_ON);
        g.setRenderingHint(RenderingHints.KEY_STROKE_CONTROL, RenderingHints.VALUE_STROKE_PURE);
    }
    static void txt(Graphics2D g, String s, int x, int y) { g.drawString(s, x, y); }

    // ---------- JSON（够用即可） ----------
    static class J {
        String s; int i = 0;
        J(String s) { this.s = s; }
        static Object parse(String s) { J j = new J(s); j.ws(); return j.val(); }
        void ws() { while (i < s.length() && Character.isWhitespace(s.charAt(i))) i++; }
        Object val() {
            ws();
            char c = s.charAt(i);
            if (c == '{') return obj();
            if (c == '[') return arr();
            if (c == '"') return str();
            if (c == 't') { i += 4; return Boolean.TRUE; }
            if (c == 'f') { i += 5; return Boolean.FALSE; }
            if (c == 'n') { i += 4; return null; }
            int st = i;
            while (i < s.length() && "-+.eE0123456789".indexOf(s.charAt(i)) >= 0) i++;
            return Double.parseDouble(s.substring(st, i));
        }
        Map<String, Object> obj() {
            Map<String, Object> m = new LinkedHashMap<>();
            i++; ws();
            if (s.charAt(i) == '}') { i++; return m; }
            while (true) {
                ws(); String k = str(); ws(); i++; ws();
                m.put(k, val()); ws();
                if (s.charAt(i) == ',') { i++; continue; }
                i++; return m;
            }
        }
        List<Object> arr() {
            List<Object> l = new ArrayList<>();
            i++; ws();
            if (s.charAt(i) == ']') { i++; return l; }
            while (true) {
                l.add(val()); ws();
                if (s.charAt(i) == ',') { i++; continue; }
                i++; return l;
            }
        }
        String str() {
            StringBuilder b = new StringBuilder(); i++;
            while (s.charAt(i) != '"') {
                char c = s.charAt(i++);
                if (c == '\\') {
                    char e = s.charAt(i++);
                    if (e == 'n') b.append('\n');
                    else if (e == 't') b.append('\t');
                    else if (e == 'u') { b.append((char) Integer.parseInt(s.substring(i, i + 4), 16)); i += 4; }
                    else b.append(e);
                } else b.append(c);
            }
            i++; return b.toString();
        }
    }
    static String esc(String s) {
        return s.replace("\\", "\\\\").replace("\"", "\\\"").replace("\n", "\\n");
    }

    // ---------- 基础控件 ----------
    /** 白卡片：14pt 圆角 + 1px 极浅描边，没有阴影、没有渐变 */
    static class Card extends JPanel {
        int r;
        Card(int r) { this.r = r; setOpaque(false); setLayout(new BorderLayout(0, 0)); }
        @Override protected void paintComponent(Graphics g0) {
            Graphics2D g = (Graphics2D) g0.create();
            hint(g);
            rr(g, 0, 0, getWidth() - 1, getHeight() - 1, r * 2, CARD);
            g.setColor(SEP);
            g.drawRoundRect(0, 0, getWidth() - 2, getHeight() - 2, r * 2, r * 2);
            g.dispose();
        }
    }

    /** 纵向堆叠容器：每个子控件占满宽度、用自己的首选高度，间距一致 */
    static class Stack extends JPanel {
        int pad, gap; Component flex;
        Stack(int pad, int gap) { this.pad = pad; this.gap = gap; setOpaque(false); setLayout(null); }
        @Override public void doLayout() {
            int y = pad, fixed = 0, n = 0;
            for (Component c : getComponents()) {
                if (!c.isVisible()) continue;
                n++;
                if (c != flex) fixed += c.getPreferredSize().height;
            }
            int avail = getHeight() - pad * 2 - gap * Math.max(0, n - 1);
            int flexH = flex == null || !flex.isVisible() ? 0
                    : Math.max(flex.getPreferredSize().height, avail - fixed);
            for (Component c : getComponents()) {
                if (!c.isVisible()) continue;
                int h = c == flex ? flexH : c.getPreferredSize().height;
                c.setBounds(pad, y, Math.max(0, getWidth() - pad * 2), h);
                y += h + gap;
            }
        }
    }

    enum BtnStyle { PRIMARY, SECONDARY, PLAIN }

    static class Btn extends JButton {
        BtnStyle st; boolean hov;
        Btn(String t, BtnStyle st) {
            super(t); this.st = st;
            setFocusPainted(false); setContentAreaFilled(false); setBorderPainted(false);
            setOpaque(false); setCursor(new Cursor(Cursor.HAND_CURSOR));
            setFont(F(13, false)); setMargin(new Insets(0, 0, 0, 0));
            setPreferredSize(new Dimension(96, 32));
            addMouseListener(new MouseAdapter() {
                public void mouseEntered(MouseEvent e) { hov = true; repaint(); }
                public void mouseExited(MouseEvent e) { hov = false; repaint(); }
            });
        }
        @Override public void paintComponent(Graphics g0) {
            Graphics2D g = (Graphics2D) g0.create();
            hint(g);
            int w = getWidth(), h = getHeight();
            boolean on = isEnabled();
            String t = getText();
            g.setFont(getFont());
            FontMetrics fm = g.getFontMetrics();
            int tw = fm.stringWidth(t);
            if (st == BtnStyle.PRIMARY) {
                Color bg = !on ? new Color(0xBFD6F2) : (getModel().isPressed() ? new Color(0x0062C4) : hov ? ACCENT2 : ACCENT);
                rr(g, 0, 0, w, h, 16, bg);
                g.setColor(Color.WHITE);
                g.drawString(t, (w - tw) / 2, (h - fm.getHeight()) / 2 + fm.getAscent());
            } else if (st == BtnStyle.SECONDARY) {
                Color bg = !on ? new Color(0xFAFAFC) : getModel().isPressed() ? new Color(0xE8E8ED) : hov ? BG : CARD;
                rr(g, 0, 0, w - 1, h - 1, 16, bg);
                g.setColor(SEP); g.drawRoundRect(0, 0, w - 2, h - 2, 16, 16);
                g.setColor(on ? LABEL : LABEL3);
                g.drawString(t, (w - tw) / 2, (h - fm.getHeight()) / 2 + fm.getAscent());
            } else {
                if (hov) rr(g, 0, 0, w, h, 12, FILL);
                g.setColor(on ? ACCENT : LABEL3);
                g.drawString(t, (w - tw) / 2, (h - fm.getHeight()) / 2 + fm.getAscent());
            }
            g.dispose();
        }
    }

    /** 小圆点状态指示 */
    static class Dot extends JComponent {
        Color c = LABEL3;
        Dot() { setOpaque(false); }
        void set(Color c) { this.c = c; repaint(); }
        @Override protected void paintComponent(Graphics g0) {
            Graphics2D g = (Graphics2D) g0.create();
            hint(g);
            g.setColor(alpha(c, 45)); g.fillOval(1, 1, getWidth() - 2, getHeight() - 2);
            g.setColor(c); g.fillOval(getWidth() / 2 - 3, getHeight() / 2 - 3, 6, 6);
            g.dispose();
        }
    }

    /** 顶部状态胶囊 */
    static class StatusPill extends JComponent {
        String text = "未连接"; Color c = LABEL2;
        void set(String t, Color c) { this.text = t; this.c = c; repaint(); }
        @Override protected void paintComponent(Graphics g0) {
            Graphics2D g = (Graphics2D) g0.create();
            hint(g);
            int w = getWidth(), h = getHeight();
            rr(g, 0, 0, w, h, h, alpha(c, 26));
            g.setColor(c); g.fillOval(12, h / 2 - 3, 6, 6);
            g.setFont(F(12, true)); g.setColor(c);
            g.drawString(text, 24, h / 2 + 4);
            g.dispose();
        }
    }

    /** Apple 风格滑杆：4pt 细轨 + 18pt 白色圆钮 */
    static class Slider extends JComponent {
        double min, max, val; Runnable onChange;
        Slider(double min, double max, double val) {
            this.min = min; this.max = max; this.val = val;
            setPreferredSize(new Dimension(200, 28));
            setCursor(new Cursor(Cursor.HAND_CURSOR));
            MouseAdapter m = new MouseAdapter() {
                public void mousePressed(MouseEvent e) { move(e.getX()); }
                public void mouseDragged(MouseEvent e) { move(e.getX()); }
            };
            addMouseListener(m); addMouseMotionListener(m);
        }
        void move(int x) {
            int x0 = 10, x1 = getWidth() - 10;
            double p = Math.max(0, Math.min(1, (x - x0) / (double) Math.max(1, x1 - x0)));
            val = min + (max - min) * p;
            if (onChange != null) onChange.run();
            repaint();
        }
        void setVal(double v) { val = Math.max(min, Math.min(max, v)); repaint(); }
        @Override protected void paintComponent(Graphics g0) {
            Graphics2D g = (Graphics2D) g0.create();
            hint(g);
            int w = getWidth(), cy = getHeight() / 2;
            int x0 = 10, x1 = w - 10;
            double p = (val - min) / (max - min);
            int tx = (int) Math.round(x0 + (x1 - x0) * p);
            rr(g, x0, cy - 2, x1 - x0, 4, 4, SEP);
            rr(g, x0, cy - 2, Math.max(2, tx - x0), 4, 4, ACCENT);
            g.setColor(alpha(Color.BLACK, 26));
            g.fillOval(tx - 9, cy - 8, 18, 18);
            g.setColor(Color.WHITE);
            g.fillOval(tx - 8, cy - 9, 18, 18);
            g.setColor(alpha(Color.BLACK, 30));
            g.drawOval(tx - 8, cy - 9, 18, 18);
            g.dispose();
        }
    }

    /** 分段控件（UISegmentedControl 观感） */
    static class Seg extends JPanel {
        String[] items; int sel; java.util.function.IntConsumer onSel;
        Seg(String[] items) {
            this.items = items;
            setOpaque(false); setLayout(null);
            setPreferredSize(new Dimension(200, 28));
            addMouseListener(new MouseAdapter() {
                public void mousePressed(MouseEvent e) {
                    int seg = Math.max(0, Math.min(items.length - 1, e.getX() / Math.max(1, getWidth() / items.length)));
                    if (seg != sel) { sel = seg; if (onSel != null) onSel.accept(sel); repaint(); }
                }
            });
            setCursor(new Cursor(Cursor.HAND_CURSOR));
        }
        void setSel(int i) { sel = i; repaint(); }
        @Override protected void paintComponent(Graphics g0) {
            Graphics2D g = (Graphics2D) g0.create();
            hint(g);
            int w = getWidth(), h = getHeight();
            rr(g, 0, 0, w, h, 8, FILL);
            int n = items.length, sw = w / n;
            int sx = sel * sw;
            g.setColor(alpha(Color.BLACK, 18));
            g.fillRoundRect(sx + 1, 2, sw - 2, h - 4, 7, 7);
            g.setColor(Color.WHITE);
            g.fillRoundRect(sx + 1, 1, sw - 2, h - 4, 7, 7);
            g.setFont(F(12, false));
            FontMetrics fm = g.getFontMetrics();
            for (int i = 0; i < n; i++) {
                g.setColor(i == sel ? LABEL : LABEL2);
                g.setFont(F(12, i == sel));
                int tw = g.getFontMetrics().stringWidth(items[i]);
                g.drawString(items[i], i * sw + (sw - tw) / 2, (h - fm.getHeight()) / 2 + fm.getAscent() + 1);
            }
            g.dispose();
        }
    }

    /** 小标签（声道 / 主箱） */
    static class Chip extends JComponent {
        String text; Color fg, bg; boolean clickable;
        Chip(String text, Color fg, Color bg) {
            this.text = text; this.fg = fg; this.bg = bg; setOpaque(false);
            setFont(F(11, true));
        }
        void set(String t, Color fg, Color bg) { this.text = t; this.fg = fg; this.bg = bg; repaint(); }
        @Override public Dimension getPreferredSize() {
            FontMetrics fm = getFontMetrics(getFont());
            return new Dimension(fm.stringWidth(text) + 18, 22);
        }
        @Override protected void paintComponent(Graphics g0) {
            Graphics2D g = (Graphics2D) g0.create();
            hint(g);
            g.setFont(getFont());
            FontMetrics fm = g.getFontMetrics();
            rr(g, 0, 0, getWidth(), getHeight(), 8, bg);
            g.setColor(fg);
            g.drawString(text, (getWidth() - fm.stringWidth(text)) / 2,
                    (getHeight() - fm.getHeight()) / 2 + fm.getAscent());
            g.dispose();
        }
    }

    /** 4.0 声道示意图：前 / 后两排，四个位置 */
    static class Plane extends JComponent {
        java.util.List<Dev> devs; int master;
        Plane(java.util.List<Dev> devs) { this.devs = devs; setOpaque(false); setPreferredSize(new Dimension(300, 170)); }
        Dev devFor(int ch) { for (Dev d : devs) if (d.ch == ch) return d; return null; }
        @Override protected void paintComponent(Graphics g0) {
            Graphics2D g = (Graphics2D) g0.create();
            hint(g);
            int w = getWidth(), h = getHeight();
            int gut = 26, gap = 8;
            int bw = (w - gut - gap) / 2;
            int bh = (h - gap) / 2;
            g.setFont(F(10, false));
            g.setColor(LABEL3);
            g.drawString("前", 6, bh / 2 + 4);
            g.drawString("后", 6, bh + gap + bh / 2 + 4);
            int[] order = {0, 1, 2, 3};
            for (int k = 0; k < 4; k++) {
                int ch = order[k];
                int x = gut + (k % 2) * (bw + gap);
                int y = (k / 2) * (bh + gap);
                Dev d = devFor(ch);
                boolean on = d != null && d.online;
                rr(g, x, y, bw, bh, 16, on ? new Color(0xF7FAFE) : new Color(0xFAFAFC));
                g.setColor(on ? alpha(ACCENT, 60) : SEP);
                g.drawRoundRect(x, y, bw - 1, bh - 1, 16, 16);
                g.setFont(F(12, true));
                g.setColor(on ? ACCENT : LABEL3);
                g.drawString(CH_SHORT[ch], x + 10, y + 18);
                g.setFont(F(10, false));
                g.setColor(on ? LABEL2 : LABEL3);
                String nm = d == null ? "未分配" : shortName(d);
                g.drawString(clip(g, nm, bw - 20), x + 10, y + bh - 10);
                if (d != null && master >= 0 && d == devAt(master)) {
                    g.setColor(alpha(ACCENT, 200));
                    g.fillOval(x + bw - 14, y + 8, 5, 5);
                }
            }
            g.dispose();
        }
        Dev devAt(int i) { return (i >= 0 && i < devs.size()) ? devs.get(i) : null; }
        static String shortName(Dev d) {
            if (d == null) return "";
            String n = d.name == null ? "" : d.name;
            int p = n.lastIndexOf('-');
            if (p > 0 && p < n.length() - 1) return n.substring(p + 1);
            return n.length() > 10 ? n.substring(0, 10) : n;
        }
        static String clip(Graphics2D g, String s, int max) {
            if (g.getFontMetrics().stringWidth(s) <= max) return s;
            while (s.length() > 1 && g.getFontMetrics().stringWidth(s + "…") > max) s = s.substring(0, s.length() - 1);
            return s + "…";
        }
    }

    static class Dev {
        String ip, name, mac, model; boolean online; int ch; double delay;
        Dev(String ip, String name, int ch) { this.ip = ip; this.name = name; this.ch = ch; }
    }

    static String modelForMac(String mac) {
        if (mac == null) return "";
        String m = mac.toLowerCase();
        switch (m) {
            case "4c:c6:4c:00:00:01":
            case "4c:c6:4c:00:00:02": return "Xiaomi Sound";
            case "d4:da:21:00:00:03": return "Xiaomi Sound Move";
            case "d4:da:21:00:00:04": return "Xiaomi Sound Move 2";
            default: break;
        }
        if (m.startsWith("4c:c6:4c")) return "Xiaomi Sound 系列";
        if (m.startsWith("d4:da:21")) return "Xiaomi Sound Move 系列";
        if (m.startsWith("90:fb:5d") || m.startsWith("78:11:dc") || m.startsWith("8c:53:c3")
            || m.startsWith("64:09:80") || m.startsWith("74:23:44") || m.startsWith("58:41:20"))
            return "小米音箱（型号未识别）";
        return "";
    }

    static class RowsPanel extends JPanel implements Scrollable {
        public Dimension getPreferredScrollableViewportSize() { return getPreferredSize(); }
        public int getScrollableUnitIncrement(java.awt.Rectangle r, int o, int d) { return 24; }
        public int getScrollableBlockIncrement(java.awt.Rectangle r, int o, int d) { return 76; }
        public boolean getScrollableTracksViewportWidth() { return true; }
        public boolean getScrollableTracksViewportHeight() {
            Container p = getParent();
            return p != null && getPreferredSize().height < p.getHeight();
        }
    }

    static JScrollPane plainScroll(Component c) {
        JScrollPane sp = new JScrollPane(c);
        sp.setOpaque(false); sp.getViewport().setOpaque(false);
        sp.setBorder(BorderFactory.createEmptyBorder());
        sp.getVerticalScrollBar().setUnitIncrement(16);
        sp.getVerticalScrollBar().setPreferredSize(new Dimension(6, 0));
        sp.getVerticalScrollBar().setUI(new BasicScrollBarUI() {
            protected void configureScrollBarColors() { thumbColor = new Color(0xC7C7CC); trackColor = new Color(0, 0, 0, 0); }
            protected JButton createDecreaseButton(int o) { return zero(); }
            protected JButton createIncreaseButton(int o) { return zero(); }
            JButton zero() { JButton b = new JButton(); b.setPreferredSize(new Dimension(0, 0)); return b; }
        });
        return sp;
    }

    // ---------- 主界面 ----------
    static class App extends JFrame {
        java.util.List<Dev> devs = new ArrayList<>();
        String mode = "4.0";
        int master = 0;
        int inCh = 4;
        double vol = 28, rear = 0, front = 0;
        String source = "loop";
        String loopDev = "(USB Audio) (2 channels)";
        File file;
        Process proc;
        volatile boolean running = false;

        JPanel body;
        StatusPill status;
        JPanel rowsPanel;
        JScrollPane listScroll;
        JLabel hintLbl, inVal, outVal, volVal, rearVal, fileLbl;
        JTextField loopField;
        Seg srcSeg;
        Slider volS, rearS;
        Btn startB, stopB, realignB, pickB;
        Plane plane;
        JTextArea log;

        App() {
            setTitle("澎湃妙播");
            setDefaultCloseOperation(DO_NOTHING_ON_CLOSE);
            setMinimumSize(new Dimension(960, 700));
            Dimension scr = Toolkit.getDefaultToolkit().getScreenSize();
            setSize(Math.min(1100, scr.width - 60), Math.min(880, scr.height - 70));
            setLocationRelativeTo(null);

            body = new JPanel(new BorderLayout(0, 0));
            body.setBackground(BG);
            setContentPane(body);

            loadAll();
            buildUi();
            rebuildRows();

            addWindowListener(new WindowAdapter() {
                public void windowClosing(WindowEvent e) { hardStop(); saveAll(); dispose(); }
                public void windowOpened(WindowEvent e) {
                    if ("loop".equals(source)) {
                        new Thread(() -> {
                            String r = resolveLoopDevice(loopField.getText().trim());
                            SwingUtilities.invokeLater(() -> { loopField.setText(r); loopField.setCaretPosition(0); });
                        }).start();
                    }
                }
            });

            Image ic = loadIcon();
            if (ic != null) {
                List<Image> imgs = new ArrayList<>();
                for (int s : new int[]{16, 20, 24, 32, 40, 48, 64, 128, 256})
                    imgs.add(ic.getScaledInstance(s, s, Image.SCALE_SMOOTH));
                setIconImages(imgs);
            }

            String shot = System.getProperty("shot");
            if (shot != null) {
                setVisible(true);
                javax.swing.Timer t = new javax.swing.Timer(7000, e -> {
                    try {
                        BufferedImage im = new BufferedImage(body.getWidth(), body.getHeight(), BufferedImage.TYPE_INT_RGB);
                        Graphics2D g = im.createGraphics();
                        body.paint(g); g.dispose();
                        javax.imageio.ImageIO.write(im, "png", new File(shot));
                        System.out.println("shot -> " + shot + "  " + im.getWidth() + "x" + im.getHeight());
                    } catch (Exception ex) { ex.printStackTrace(); }
                    System.exit(0);
                });
                t.setRepeats(false); t.start();
            }
            if (System.getProperty("scan") != null) {
                scan();
                javax.swing.Timer t = new javax.swing.Timer(14000, e -> {
                    for (Dev d : devs) System.out.println("DEV " + d.ip + " name=" + d.name + " ch=" + d.ch + " online=" + d.online);
                    System.exit(0);
                });
                t.setRepeats(false); t.start();
            } else {
                javax.swing.Timer auto = new javax.swing.Timer(700, e -> scan());
                auto.setRepeats(false); auto.start();
            }
        }

        static Image loadIcon() {
            try {
                InputStream in = MiPlay4.class.getResourceAsStream("/icon.png");
                if (in != null) return javax.imageio.ImageIO.read(in);
            } catch (Exception ignored) {}
            try {
                File f = new File(HOOK, "icon.png");
                if (f.isFile()) return javax.imageio.ImageIO.read(f);
            } catch (Exception ignored) {}
            return null;
        }

        JLabel lbl(String t, int sz, boolean bold, Color c) {
            JLabel l = new JLabel(t);
            l.setFont(F(sz, bold));
            l.setForeground(c);
            l.setAlignmentX(LEFT_ALIGNMENT);
            return l;
        }

        // ---------- 界面 ----------
        void buildUi() {
            body.add(header(), BorderLayout.NORTH);
            body.add(center(), BorderLayout.CENTER);
            body.add(footer(), BorderLayout.SOUTH);
        }

        Component header() {
            JPanel hd = new JPanel(new BorderLayout()) {
                @Override protected void paintComponent(Graphics g0) {
                    Graphics2D g = (Graphics2D) g0.create();
                    hint(g);
                    g.setColor(BG); g.fillRect(0, 0, getWidth(), getHeight());
                    g.dispose();
                }
            };
            hd.setOpaque(false);
            hd.setBorder(BorderFactory.createEmptyBorder(22, 24, 14, 24));

            JPanel left = new JPanel(new FlowLayout(FlowLayout.LEFT, 14, 0));
            left.setOpaque(false);
            Image ic = loadIcon();
            JComponent badge = new JComponent() {
                @Override protected void paintComponent(Graphics g0) {
                    Graphics2D g = (Graphics2D) g0.create();
                    hint(g);
                    if (ic != null) {
                        Shape old = g.getClip();
                        g.setClip(new RoundRectangle2D.Float(0, 0, 40, 40, 18, 18));
                        g.drawImage(ic, 0, 0, 40, 40, null);
                        g.setClip(old);
                    } else {
                        rr(g, 0, 0, 40, 40, 18, ACCENT);
                    }
                    g.dispose();
                }
            };
            badge.setPreferredSize(new Dimension(40, 40));

            JPanel tl = new JPanel();
            tl.setOpaque(false);
            tl.setLayout(new BoxLayout(tl, BoxLayout.Y_AXIS));
            JLabel t = lbl("澎湃妙播", 21, true, LABEL);
            JLabel s = lbl("四台小米音箱 · 4.0 声道矩阵", 12, false, LABEL2);
            tl.add(t);
            tl.add(Box.createVerticalStrut(3));
            tl.add(s);

            left.add(badge);
            left.add(tl);

            status = new StatusPill();
            status.set("扫描中", LABEL2);
            status.setPreferredSize(new Dimension(112, 28));

            JPanel right = new JPanel(new FlowLayout(FlowLayout.RIGHT, 0, 6));
            right.setOpaque(false);
            right.add(status);

            hd.add(left, BorderLayout.WEST);
            hd.add(right, BorderLayout.EAST);
            return hd;
        }

        Component center() {
            JPanel c = new JPanel(new GridBagLayout());
            c.setOpaque(false);
            c.setBorder(BorderFactory.createEmptyBorder(0, 24, 0, 24));

            GridBagConstraints gc = new GridBagConstraints();
            gc.gridy = 0;
            gc.fill = GridBagConstraints.BOTH;
            gc.weighty = 1;

            gc.gridx = 0; gc.weightx = 0.56;
            gc.insets = new Insets(0, 0, 20, 10);
            c.add(devCard(), gc);

            gc.gridx = 1; gc.weightx = 0.44;
            gc.insets = new Insets(0, 10, 20, 0);
            c.add(rightCol(), gc);
            return c;
        }

        Component devCard() {
            Card card = new Card(14);
            Stack st = new Stack(18, 12);
            card.add(st, BorderLayout.CENTER);

            JPanel head = new JPanel(new BorderLayout());
            head.setOpaque(false);
            head.add(lbl("音响", 15, true, LABEL), BorderLayout.WEST);
            Btn rescan = new Btn("重新扫描", BtnStyle.PLAIN);
            rescan.setPreferredSize(new Dimension(76, 24));
            rescan.addActionListener(e -> scan());
            head.add(rescan, BorderLayout.EAST);
            head.setPreferredSize(new Dimension(10, 26));
            st.add(head);

            JLabel sub = lbl("点声道标签可改分配，双击名称可重命名", 11, false, LABEL2);
            sub.setPreferredSize(new Dimension(10, 16));
            st.add(sub);

            rowsPanel = new RowsPanel();
            rowsPanel.setOpaque(false);
            rowsPanel.setLayout(new BoxLayout(rowsPanel, BoxLayout.Y_AXIS));
            listScroll = plainScroll(rowsPanel);
            listScroll.setPreferredSize(new Dimension(10, 260));
            st.flex = listScroll;
            st.add(listScroll);

            JPanel foot = new JPanel(new BorderLayout());
            foot.setOpaque(false);
            foot.setBorder(BorderFactory.createEmptyBorder(0, 18, 14, 18));
            hintLbl = lbl(" ", 11, false, LABEL3);
            foot.add(hintLbl, BorderLayout.WEST);
            card.add(foot, BorderLayout.SOUTH);

            return card;
        }

        Component rightCol() {
            JPanel col = new JPanel();
            col.setOpaque(false);
            col.setLayout(new BoxLayout(col, BoxLayout.Y_AXIS));

            // ---- 声道 ----
            Card ch = new Card(14);
            Stack s1 = new Stack(18, 8);
            s1.add(section("声道", "4.0"));
            plane = new Plane(devs);
            plane.setPreferredSize(new Dimension(10, 96));
            s1.add(plane);
            outVal = lbl("4.0 声道矩阵", 12, false, LABEL);
            inVal = lbl("4 声道", 12, false, LABEL);
            s1.add(infoRow("输出", outVal));
            s1.add(infoRow("输入", inVal));
            ch.add(s1, BorderLayout.CENTER);
            ch.setPreferredSize(new Dimension(10, 218));
            ch.setMaximumSize(new Dimension(Integer.MAX_VALUE, 218));
            col.add(ch);
            col.add(Box.createVerticalStrut(14));

            // ---- 音量与播放 ----
            Card pc = new Card(14);
            Stack s3 = new Stack(18, 8);

            JPanel vh = new JPanel(new BorderLayout());
            vh.setOpaque(false);
            vh.add(lbl("音量", 15, true, LABEL), BorderLayout.WEST);
            volVal = lbl(((int) vol) + "%", 15, true, ACCENT);
            vh.add(volVal, BorderLayout.EAST);
            vh.setPreferredSize(new Dimension(10, 22));
            s3.add(vh);

            volS = new Slider(0, 100, vol);
            volS.setPreferredSize(new Dimension(10, 24));
            volS.onChange = () -> {
                vol = Math.round(volS.val);
                volVal.setText(((int) vol) + "%");
                writeCtrl();
            };
            s3.add(volS);

            JPanel rh = new JPanel(new BorderLayout());
            rh.setOpaque(false);
            rh.add(lbl("后置增益", 12, false, LABEL2), BorderLayout.WEST);
            rearVal = lbl(fmtDb(rear), 12, false, LABEL);
            rh.add(rearVal, BorderLayout.EAST);
            rh.setPreferredSize(new Dimension(10, 18));
            s3.add(rh);

            rearS = new Slider(-12, 6, rear);
            rearS.setPreferredSize(new Dimension(10, 24));
            rearS.onChange = () -> {
                rear = Math.round(rearS.val * 2) / 2.0;
                rearVal.setText(fmtDb(rear));
                writeCtrl();
            };
            s3.add(rearS);

            srcSeg = new Seg(new String[]{"系统回环", "音频文件"});
            srcSeg.setPreferredSize(new Dimension(10, 26));
            srcSeg.setSel(source.equals("file") ? 1 : 0);
            srcSeg.onSel = i -> { source = i == 0 ? "loop" : "file"; updateSrcUi(); };
            s3.add(srcSeg);

            loopField = new JTextField(loopDev);
            loopField.setFont(F(12, false));
            loopField.setForeground(LABEL);
            loopField.setBackground(new Color(0xFAFAFC));
            loopField.setCaretColor(LABEL);
            loopField.setBorder(BorderFactory.createCompoundBorder(
                    BorderFactory.createLineBorder(SEP, 1, true),
                    BorderFactory.createEmptyBorder(4, 9, 4, 9)));
            loopField.setPreferredSize(new Dimension(10, 26));
            s3.add(loopField);

            JPanel fileRow = new JPanel(new BorderLayout(8, 0));
            fileRow.setOpaque(false);
            pickB = new Btn("选择文件", BtnStyle.SECONDARY);
            pickB.setPreferredSize(new Dimension(80, 26));
            pickB.addActionListener(e -> pickFile());
            fileLbl = lbl("未选择文件", 11, false, LABEL3);
            fileRow.add(pickB, BorderLayout.WEST);
            fileRow.add(fileLbl, BorderLayout.CENTER);
            fileRow.setPreferredSize(new Dimension(10, 26));
            s3.add(fileRow);

            JPanel btns = new JPanel(new GridLayout(1, 3, 8, 0));
            btns.setOpaque(false);
            startB = new Btn("开始播放", BtnStyle.PRIMARY);
            startB.setPreferredSize(new Dimension(10, 34));
            startB.addActionListener(e -> doStart());
            stopB = new Btn("停止", BtnStyle.SECONDARY);
            stopB.addActionListener(e -> doStop());
            realignB = new Btn("重新对齐", BtnStyle.SECONDARY);
            realignB.addActionListener(e -> doRealign());
            btns.add(startB); btns.add(stopB); btns.add(realignB);
            btns.setPreferredSize(new Dimension(10, 34));
            s3.add(btns);

            pc.add(s3, BorderLayout.CENTER);
            pc.setPreferredSize(new Dimension(10, 288));
            pc.setMaximumSize(new Dimension(Integer.MAX_VALUE, 288));
            col.add(pc);
            col.add(Box.createVerticalGlue());

            updateSrcUi();
            JScrollPane sc = plainScroll(col);
            sc.setHorizontalScrollBarPolicy(ScrollPaneConstants.HORIZONTAL_SCROLLBAR_NEVER);
            return sc;
        }

        Component section(String title, String right) {
            JPanel p = new JPanel(new BorderLayout());
            p.setOpaque(false);
            p.add(lbl(title, 15, true, LABEL), BorderLayout.WEST);
            if (right != null) p.add(lbl(right, 11, false, LABEL3), BorderLayout.EAST);
            p.setPreferredSize(new Dimension(10, 24));
            return p;
        }

        Component infoRow(String k, JLabel v) {
            JPanel p = new JPanel(new BorderLayout());
            p.setOpaque(false);
            p.add(lbl(k, 11, false, LABEL3), BorderLayout.WEST);
            p.add(v, BorderLayout.EAST);
            p.setPreferredSize(new Dimension(10, 18));
            return p;
        }

        Component footer() {
            JPanel wrap = new JPanel(new BorderLayout());
            wrap.setOpaque(false);
            wrap.setBorder(BorderFactory.createEmptyBorder(0, 24, 20, 24));

            Card card = new Card(14);
            card.setLayout(new BorderLayout(0, 6));
            card.setBorder(BorderFactory.createEmptyBorder(11, 16, 11, 16));
            card.setPreferredSize(new Dimension(10, 96));
            card.add(lbl("运行日志", 11, true, LABEL3), BorderLayout.NORTH);

            log = new JTextArea();
            log.setEditable(false);
            log.setLineWrap(true);
            log.setWrapStyleWord(true);
            log.setText("准备就绪。扫描到音箱后点「开始播放」。\n");
            log.setFont(new Font("Microsoft YaHei UI", Font.PLAIN, 12));
            log.setBackground(CARD);
            log.setForeground(new Color(0x39, 0x3A, 0x3F));
            log.setBorder(BorderFactory.createEmptyBorder(2, 0, 0, 0));
            card.add(plainScroll(log), BorderLayout.CENTER);
            wrap.add(card, BorderLayout.CENTER);
            return wrap;
        }

        static String fmtDb(double v) { return (v > 0 ? "+" : "") + String.format(Locale.US, "%.1f dB", v); }

        // ---------- 数据 ----------
        String rd(String name) throws IOException {
            String s = new String(Files.readAllBytes(Paths.get(HOOK, name)), StandardCharsets.UTF_8);
            if (s.startsWith("\uFEFF")) s = s.substring(1);
            return s;
        }

        void loadAll() {
            try {
                Object o = J.parse(rd("layout.json"));
                if (o instanceof Map) {
                    Map m = (Map) o;
                    Object d = m.get("devices");
                    if (d instanceof List) {
                        for (Object x : (List) d) {
                            Map dm = (Map) x;
                            String ip = String.valueOf(dm.get("ip"));
                            String nm = String.valueOf(dm.getOrDefault("name", ip));
                            int ch = (int) Math.round((Double) dm.getOrDefault("ch", -1.0));
                            Dev dv = new Dev(ip, nm, ch);
                            Object mc = dm.get("mac");
                            if (mc != null) dv.mac = normMac(String.valueOf(mc));
                            Object md = dm.get("model");
                            if (md != null) dv.model = String.valueOf(md);
                            devs.add(dv);
                        }
                    }
                    master = (int) Math.round((Double) m.getOrDefault("master", 0.0));
                }
            } catch (Exception ignored) {}
            if (devs.isEmpty()) {
                Dev d0 = new Dev("192.168.1.10", "小爱音箱-A", 0); d0.mac = "4c:c6:4c:00:00:01"; devs.add(d0);
                Dev d1 = new Dev("192.168.1.11", "小爱音箱-B", 1); d1.mac = "4c:c6:4c:00:00:02"; devs.add(d1);
                Dev d2 = new Dev("192.168.1.12", "SoundMove-A", 2); d2.mac = "d4:da:21:00:00:03"; devs.add(d2);
                Dev d3 = new Dev("192.168.1.13", "SoundMove-B", 3); d3.mac = "d4:da:21:00:00:04"; devs.add(d3);
            }
            for (Dev d : devs) if (d.model == null || d.model.isEmpty()) d.model = modelForMac(d.mac);
            try {
                Object o = J.parse(rd("app_ctrl.json"));
                if (o instanceof Map) {
                    Map m = (Map) o;
                    vol = (Double) m.getOrDefault("vol", 28.0);
                    rear = (Double) m.getOrDefault("rear", 0.0);
                    front = (Double) m.getOrDefault("front", 0.0);
                }
            } catch (Exception ignored) {}
            try {
                Object o = J.parse(rd("app_cfg.json"));
                if (o instanceof Map) {
                    Map m = (Map) o;
                    source = String.valueOf(m.getOrDefault("mode", "loop"));
                    if (!"file".equals(source)) source = "loop";
                    Object dv = m.get("dev");
                    if (dv != null) loopDev = dv.toString();
                    Object fp = m.get("file");
                    if (fp != null && fp.toString().length() > 0) file = new File(fp.toString());
                }
            } catch (Exception ignored) {}
            try {
                Object o = J.parse(rd("trim.json"));
                if (o instanceof Map) {
                    List<?> tr = (List) ((Map) o).get("trim_ms");
                    if (tr != null) for (int i = 0; i < devs.size() && i < tr.size(); i++)
                        devs.get(i).delay = ((Number) tr.get(i)).doubleValue();
                }
            } catch (Exception ignored) {}
            if (master >= devs.size()) master = 0;
        }

        void saveAll() {
            writeLayout();
            writeCtrl();
            try {
                String cfg = "{\"mode\": \"" + source + "\", \"dev\": \"" + esc(loopDev) + "\", \"file\": \""
                        + esc(file == null ? "" : file.getAbsolutePath()) + "\", \"vol\": " + vol
                        + ", \"front\": " + front + ", \"rear\": " + rear + ", \"auto\": true}";
                Files.write(Paths.get(HOOK, "app_cfg.json"), cfg.getBytes(StandardCharsets.UTF_8));
            } catch (IOException ignored) {}
        }

        void writeLayout() {
            StringBuilder b = new StringBuilder("{\n  \"devices\": [\n");
            for (int i = 0; i < devs.size(); i++) {
                Dev d = devs.get(i);
                b.append("    { \"ip\": \"").append(esc(d.ip)).append("\", \"name\": \"").append(esc(d.name))
                        .append("\", \"mac\": \"").append(esc(d.mac == null ? "" : d.mac))
                        .append("\", \"model\": \"").append(esc(d.model == null ? "" : d.model))
                        .append("\", \"ch\": ").append(d.ch).append(" }");
                b.append(i == devs.size() - 1 ? "\n" : ",\n");
            }
            b.append("  ],\n  \"mode\": \"").append(mode).append("\",\n  \"in_ch\": ").append(inCh)
                    .append(",\n  \"master\": ").append(master)
                    .append(",\n  \"realign_min\": 0\n}\n");
            try { Files.write(Paths.get(HOOK, "layout.json"), b.toString().getBytes(StandardCharsets.UTF_8)); }
            catch (IOException e) { log("!! 写 layout.json 失败 " + e.getMessage()); }
        }

        void writeCtrl() {
            String s = String.format(Locale.US, "{\"vol\": %d, \"front\": %.2f, \"rear\": %.1f}", (int) vol, front, rear);
            try { Files.write(Paths.get(HOOK, "app_ctrl.json"), s.getBytes(StandardCharsets.UTF_8)); }
            catch (IOException e) { log("!! 写 app_ctrl.json 失败 " + e.getMessage()); }
        }

        // ---------- 音响行 ----------
        void rebuildRows() {
            rowsPanel.removeAll();
            for (int i = 0; i < devs.size(); i++) rowsPanel.add(new Row(i));
            rowsPanel.setPreferredSize(new Dimension(10, Math.max(66, devs.size() * 66)));
            rowsPanel.revalidate(); rowsPanel.repaint();
            if (hintLbl != null) {
                int used = 0;
                for (Dev d : devs) if (d.ch >= 0) used++;
                long on = devs.stream().filter(d -> d.online).count();
                hintLbl.setText("在线 " + on + " 台 · 已分配 " + used + "/4");
            }
            if (plane != null) plane.repaint();
        }

        class Row extends JPanel {
            int idx; Dot dot; Chip chChip; Chip star; JLabel nm, sb;
            Row(int i) {
                idx = i;
                setOpaque(false);
                setLayout(null);
                setPreferredSize(new Dimension(10, 66));
                setMaximumSize(new Dimension(Integer.MAX_VALUE, Integer.MAX_VALUE));
                Dev d = devs.get(i);

                dot = new Dot();
                dot.set(d.online ? GREEN : (d.ch >= 0 ? ORANGE : LABEL3));
                add(dot);

                nm = lbl(d.name, 14, true, LABEL);
                add(nm);

                sb = lbl((d.model == null || d.model.isEmpty() ? "未知型号" : d.model) + "  ·  " + d.ip, 11, false, LABEL2);
                add(sb);

                chChip = new Chip(d.ch >= 0 ? CH_NAMES[d.ch] : "未分配",
                        d.ch >= 0 ? ACCENT : LABEL2, d.ch >= 0 ? alpha(ACCENT, 22) : FILL);
                chChip.setCursor(new Cursor(Cursor.HAND_CURSOR));
                chChip.addMouseListener(new MouseAdapter() {
                    public void mousePressed(MouseEvent e) { pickChannel(chChip); }
                });
                add(chChip);

                star = new Chip(master == i ? "★" : "☆",
                        master == i ? ACCENT : LABEL3, master == i ? alpha(ACCENT, 26) : new Color(0, 0, 0, 0));
                star.setCursor(new Cursor(Cursor.HAND_CURSOR));
                star.addMouseListener(new MouseAdapter() {
                    public void mousePressed(MouseEvent e) { master = idx; writeLayout(); rebuildRows(); }
                });
                add(star);

                addMouseListener(new MouseAdapter() {
                    public void mouseClicked(MouseEvent e) {
                        if (e.getClickCount() != 2) return;
                        Dev dd = devs.get(idx);
                        Object r = JOptionPane.showInputDialog(Row.this, "给这台音箱起个名字",
                                "重命名音箱", JOptionPane.PLAIN_MESSAGE, null, null, dd.name);
                        if (r == null) return;
                        String n = String.valueOf(r).trim();
                        if (n.isEmpty()) return;
                        dd.name = n;
                        writeLayout();
                        rebuildRows();
                    }
                });
            }

            void pickChannel(Component at) {
                JPopupMenu pm = new JPopupMenu();
                pm.setBackground(CARD);
                pm.setBorder(BorderFactory.createLineBorder(SEP, 1, true));
                String[] opts = {"未分配", CH_NAMES[0], CH_NAMES[1], CH_NAMES[2], CH_NAMES[3]};
                int[] vals = {-1, 0, 1, 2, 3};
                for (int k = 0; k < opts.length; k++) {
                    final int want = vals[k];
                    JMenuItem mi = new JMenuItem((devs.get(idx).ch == want ? "✓  " : "    ") + opts[k]);
                    mi.setFont(F(12, false));
                    mi.setForeground(LABEL);
                    mi.setBackground(CARD);
                    mi.setBorder(BorderFactory.createEmptyBorder(6, 10, 6, 16));
                    mi.addActionListener(ev -> {
                        if (want >= 0) for (int q = 0; q < devs.size(); q++)
                            if (q != idx && devs.get(q).ch == want) devs.get(q).ch = -1;
                        devs.get(idx).ch = want;
                        writeLayout();
                        rebuildRows();
                    });
                    pm.add(mi);
                }
                pm.show(at, 0, at.getHeight());
            }

            @Override public void doLayout() {
                int w = getWidth(), h = getHeight();
                int x = 6;
                nm.setBounds(x + 22, 10, Math.max(60, w - 200), 20);
                sb.setBounds(x + 22, 30, Math.max(60, w - 200), 16);
                dot.setBounds(x, h / 2 - 8, 16, 16);
                int cw = chChip.getPreferredSize().width;
                chChip.setBounds(w - cw - 100, h / 2 - 11, cw, 22);
                int sw = star.getPreferredSize().width;
                star.setBounds(w - sw - 6, h / 2 - 11, sw, 22);
            }

            @Override protected void paintComponent(Graphics g0) {
                Graphics2D g = (Graphics2D) g0.create();
                hint(g);
                if (idx > 0) {
                    g.setColor(SEP);
                    g.drawLine(0, 0, getWidth(), 0);
                }
                if (master == idx) rr(g, 0, 6, getWidth(), getHeight() - 12, 12, alpha(ACCENT, 12));
                g.dispose();
            }
        }

        // ---------- 行为 ----------
        void log(String s) {
            SwingUtilities.invokeLater(() -> {
                log.append(s + "\n");
                int n = log.getLineCount();
                if (n > 500) {
                    String t = log.getText();
                    int cut = t.indexOf('\n');
                    if (cut > 0) log.setText(t.substring(cut + 1));
                }
                log.setCaretPosition(log.getDocument().getLength());
            });
        }

        void setInLabel(String s) { SwingUtilities.invokeLater(() -> { if (inVal != null) inVal.setText(s); }); }

        void updateSrcUi() {
            boolean isFile = source.equals("file");
            loopField.setEnabled(!isFile);
            loopField.setForeground(isFile ? LABEL3 : LABEL);
            fileLbl.setText(file == null ? "未选择文件" : file.getName());
            fileLbl.setForeground(file == null && isFile ? ORANGE : LABEL3);
        }

        void pickFile() {
            JFileChooser fc = new JFileChooser(new File(HOOK));
            if (fc.showOpenDialog(this) == JFileChooser.APPROVE_OPTION) {
                file = fc.getSelectedFile();
                source = "file";
                srcSeg.setSel(1);
                updateSrcUi();
                saveAll();
            }
        }

        void scan() {
            log("扫描局域网 …");
            new Thread(() -> {
                String me = localIp();
                if (me == null) { log("!! 找不到本机局域网地址"); return; }
                String prefix = me.substring(0, me.lastIndexOf('.') + 1);
                ExecutorService pool = Executors.newFixedThreadPool(64);
                List<Future<String>> fs = new ArrayList<>();
                for (int i = 1; i <= 254; i++) {
                    String ip = prefix + i;
                    fs.add(pool.submit(() -> {
                        try (Socket s = new Socket()) {
                            s.connect(new InetSocketAddress(ip, 8899), 90);
                            return ip;
                        } catch (Exception e) { return null; }
                    }));
                }
                List<String> found = new ArrayList<>();
                for (Future<String> f : fs) try { String ip = f.get(); if (ip != null) found.add(ip); } catch (Exception ignored) {}
                pool.shutdown();
                Collections.sort(found, (a, b) -> {
                    String[] x = a.split("\\."), y = b.split("\\.");
                    return Integer.parseInt(x[3]) - Integer.parseInt(y[3]);
                });
                Map<String, String> arp = arpTable();
                SwingUtilities.invokeLater(() -> {
                    Set<String> fset = new HashSet<>(found);
                    for (Dev d : devs) d.online = fset.contains(d.ip);
                    Map<String, Dev> byMac = new HashMap<>();
                    for (Dev d : devs) if (d.mac != null && !d.mac.isEmpty()) byMac.put(d.mac, d);
                    for (String ip : found) {
                        String mac = normMac(arp.get(ip));
                        Dev d = mac.isEmpty() ? null : byMac.get(mac);
                        if (d == null) for (Dev x : devs) if (x.ip.equals(ip)) { d = x; break; }
                        if (d != null) {
                            if (!d.ip.equals(ip)) {
                                log("设备换 IP：" + d.name + "  " + d.ip + " → " + ip);
                                d.ip = ip;
                            }
                            if (!mac.isEmpty() && (d.mac == null || d.mac.isEmpty())) {
                                d.mac = mac;
                                if (d.model == null || d.model.isEmpty()) d.model = modelForMac(mac);
                                byMac.put(mac, d);
                            }
                            d.online = true;
                        } else {
                            int free = -1;
                            for (int cc = 0; cc < 4; cc++) {
                                boolean used = false;
                                for (Dev x : devs) if (x.ch == cc) used = true;
                                if (!used) { free = cc; break; }
                            }
                            Dev nd = new Dev(ip, "小米音箱 ·" + ip.substring(ip.lastIndexOf('.') + 1), free);
                            nd.mac = mac;
                            nd.model = modelForMac(mac);
                            devs.add(nd);
                        }
                    }
                    for (int i = 0; i < devs.size(); i++) {
                        for (int k = devs.size() - 1; k > i; k--) {
                            Dev a = devs.get(i), b = devs.get(k);
                            boolean sameIp = a.ip.equals(b.ip);
                            boolean sameMac = a.mac != null && !a.mac.isEmpty() && a.mac.equals(b.mac);
                            if (sameIp || sameMac) {
                                if (b.ch >= 0 && a.ch < 0) { devs.set(i, b); devs.remove(k); i--; break; }
                                devs.remove(k);
                            }
                        }
                    }
                    if (master >= devs.size()) master = 0;
                    rebuildRows();
                    log("扫描完成：在线 " + found.size() + " 台");
                    if (!running) status.set("在线 " + found.size() + " 台", found.size() > 0 ? GREEN : ORANGE);
                });
            }).start();
        }

        static String normMac(String s) {
            if (s == null) return "";
            s = s.trim().toLowerCase().replace('-', ':');
            if (s.length() != 17) return "";
            return s;
        }

        static Map<String, String> arpTable() {
            Map<String, String> m = new HashMap<>();
            try {
                Process p = new ProcessBuilder("arp", "-a").redirectErrorStream(true).start();
                BufferedReader r = new BufferedReader(new InputStreamReader(p.getInputStream(), StandardCharsets.UTF_8));
                String line;
                while ((line = r.readLine()) != null) {
                    String[] t = line.trim().split("\\s+");
                    if (t.length >= 2 && t[0].matches("\\d+\\.\\d+\\.\\d+\\.\\d+")) {
                        String mac = normMac(t[1]);
                        if (!mac.isEmpty()) m.put(t[0], mac);
                    }
                }
                r.close();
                p.waitFor();
            } catch (Exception ignored) {}
            return m;
        }

        String localIp() {
            try {
                for (NetworkInterface ni : Collections.list(NetworkInterface.getNetworkInterfaces())) {
                    if (!ni.isUp() || ni.isLoopback()) continue;
                    for (InetAddress ia : Collections.list(ni.getInetAddresses())) {
                        if (ia instanceof Inet4Address && ia.isSiteLocalAddress()) return ia.getHostAddress();
                    }
                }
            } catch (Exception ignored) {}
            return null;
        }

        String resolveLoopDevice(String wanted) {
            try {
                ProcessBuilder pb = new ProcessBuilder(PY, "-u", "list_loops.py");
                pb.directory(new File(HOOK));
                utf8Env(pb);
                pb.redirectErrorStream(true);
                Process p = pb.start();
                List<String> lines = new ArrayList<>();
                try (BufferedReader r = new BufferedReader(new InputStreamReader(p.getInputStream(), StandardCharsets.UTF_8))) {
                    String s;
                    while ((s = r.readLine()) != null) lines.add(s.trim());
                }
                p.waitFor(4, TimeUnit.SECONDS);
                String def = null;
                List<String> devices = new ArrayList<>();
                for (String s : lines) {
                    if (s.startsWith("DEFAULT:")) def = s.substring(8).trim();
                    else if (s.startsWith("<")) devices.add(s.split("\t", 2)[0].trim());
                }
                if (devices.isEmpty()) return wanted;
                if (def != null && !def.isEmpty()) return def;
                String core = wanted.replaceAll("\\([^)]*channels?\\)", "").trim();
                for (String d : devices) {
                    if (d.toLowerCase().contains(wanted.toLowerCase()) ||
                            (!core.isEmpty() && d.toLowerCase().contains(core.toLowerCase()))) return d;
                }
                String fallback = null;
                for (String d : devices) {
                    String l = d.toLowerCase();
                    if (l.contains("voicemeeter") || l.contains("cable")) continue;
                    if (l.contains("扬声器") || l.contains("speaker") || l.contains("耳机") ||
                            l.contains("headphone") || l.contains("音频") || l.contains("audio")) {
                        fallback = d;
                        break;
                    }
                }
                if (fallback != null) {
                    log("回环设备「" + wanted + "」已不存在，改用「" + fallback + "」");
                    return fallback;
                }
                return wanted;
            } catch (Exception e) {
                log("!! 枚举回环设备失败：" + e.getMessage());
            }
            return wanted;
        }

        void doStart() {
            if (running) return;
            if ("file".equals(source) && (file == null || !file.exists())) { log("!! 先选一个音频文件"); return; }
            String src;
            if ("loop".equals(source)) {
                src = resolveLoopDevice(loopField.getText().trim());
                loopDev = src;
                if (!src.equals(loopField.getText().trim())) { loopField.setText(src); loopField.setCaretPosition(0); }
            } else {
                src = file.getAbsolutePath();
            }
            if (proc != null && proc.isAlive()) {
                hardStop();
                try { Thread.sleep(400); } catch (InterruptedException ignored) {}
            }
            saveAll();
            writeCtrl();
            List<String> cmd = new ArrayList<>(Arrays.asList(PY, "-u", "engine.py", "loop".equals(source) ? "loop" : "file",
                    src, "--vol", String.valueOf((int) vol), "--front", String.format(Locale.US, "%.2f", front),
                    "--rear", String.format(Locale.US, "%.2f", rear),
                    "--ch", "4"));
            log("启动引擎 …");
            try {
                Path runLog = Paths.get(HOOK, "engine_last.log");
                Files.write(runLog, ("[" + java.time.LocalDateTime.now() + "] 启动: " + String.join(" ", cmd) + System.lineSeparator())
                        .getBytes(StandardCharsets.UTF_8), StandardOpenOption.CREATE, StandardOpenOption.TRUNCATE_EXISTING);
                ProcessBuilder pb = new ProcessBuilder(cmd);
                pb.directory(new File(HOOK));
                utf8Env(pb);
                pb.redirectErrorStream(true);
                Files.deleteIfExists(Paths.get(HOOK, "mute.flag"));
                Files.deleteIfExists(Paths.get(HOOK, "resume.flag"));
                Files.deleteIfExists(Paths.get(HOOK, "flush.seq"));
                proc = pb.start();
                running = true;
                status.set("准备中", ORANGE);
                startB.setEnabled(false);
                setInLabel("读取中");
                new Thread(() -> {
                    boolean gotAudio = false, failed = false;
                    try (BufferedReader r = new BufferedReader(new InputStreamReader(proc.getInputStream(), StandardCharsets.UTF_8))) {
                        String s;
                        while ((s = r.readLine()) != null) {
                            log(s);
                            try {
                                Files.write(runLog, (s + System.lineSeparator()).getBytes(StandardCharsets.UTF_8),
                                        StandardOpenOption.CREATE, StandardOpenOption.APPEND);
                            } catch (IOException ignored) {}
                            if (s.contains("开始推送") || s.contains("[dbg] 写 ch")) gotAudio = true;
                            if (s.contains("检测到立体声源")) setInLabel("2 声道 · 自动上混");
                            else if (s.contains("分频:")) setInLabel("4 声道");
                            if (s.contains("就绪 4/4") || s.contains("统一起播")) status.set("播放中", GREEN);
                            if (s.contains("未就绪") || s.contains("放弃本次播放") ||
                                    s.contains("回环设备无法采集") || s.contains("没有采集到任何音频")) {
                                failed = true;
                                status.set("未就绪", REDC);
                            }
                        }
                    } catch (Exception ignored) {}
                    int code = 0;
                    try { code = proc.exitValue(); } catch (Exception ignored) {}
                    final int fc = code;
                    final boolean audio = gotAudio;
                    final boolean bad = failed;
                    SwingUtilities.invokeLater(() -> {
                        running = false;
                        startB.setEnabled(true);
                        if (bad || fc == 2 || !audio) status.set("未就绪", REDC);
                        else if (fc != 0) status.set("引擎退出 " + fc, REDC);
                        else status.set("已停止", LABEL2);
                    });
                }).start();
            } catch (IOException e) {
                log("!! 启动失败: " + e.getMessage());
                status.set("启动失败", REDC);
            }
        }

        void hardStop() {
            if (proc == null) return;
            running = false;
            try { Files.write(Paths.get(HOOK, "stopall.flag"), "1".getBytes(StandardCharsets.UTF_8)); }
            catch (IOException ignored) {}
            try {
                for (int i = 0; i < 25 && proc.isAlive(); i++) Thread.sleep(100);
            } catch (InterruptedException ignored) {}
            if (proc.isAlive()) {
                try {
                    new ProcessBuilder("taskkill", "/PID", String.valueOf(proc.pid()), "/T", "/F")
                            .redirectErrorStream(true).start().waitFor();
                } catch (Exception ignored) {}
            }
            proc = null;
        }

        void stopNow() {
            if (proc == null) return;
            running = false;
            hardStop();
            startB.setEnabled(false);
            status.set("释放中", ORANGE);
            javax.swing.Timer t = new javax.swing.Timer(5000, e -> {
                if (!running) { startB.setEnabled(true); status.set("就绪", LABEL2); }
            });
            t.setRepeats(false);
            t.start();
            log("已停止，正在释放四台会话");
        }

        void doStop() { stopNow(); }

        void doRealign() {
            if (!running) { log("!! 先开始播放再对齐"); return; }
            try {
                Files.write(Paths.get(HOOK, "recast.flag"), "1".getBytes(StandardCharsets.UTF_8));
                log("已请求四台重新对齐（约 3 秒空档）");
            } catch (IOException e) { log("!! 请求失败 " + e.getMessage()); }
        }
    }
}