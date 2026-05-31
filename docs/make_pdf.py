#!/usr/bin/env python3
import sys
import markdown
import pdfkit
import os

def render_stylish_pdf(md_file, pdf_output):
    with open(md_file, "r") as f:
        md_content = f.read()

    html_content = markdown.markdown(md_content, extensions=['extra', 'tables', 'fenced_code', 'toc'])
    
    # Deep, stylish neon/dark theme CSS
    css_content = """
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@300;400;600;800&family=Fira+Code:wght@400;600&display=swap');
    
    body {
        font-family: 'Inter', sans-serif;
        background-color: #0f111a;
        color: #e4e4e4;
        line-height: 1.6;
        padding: 40px;
        margin: 0;
    }
    
    h1 {
        font-size: 3em;
        font-weight: 800;
        color: #00e5ff;
        text-transform: uppercase;
        letter-spacing: 2px;
        border-bottom: 2px solid #2a2e41;
        padding-bottom: 10px;
        margin-bottom: 30px;
    }
    
    h2 {
        font-size: 2em;
        font-weight: 600;
        color: #ff007f;
        margin-top: 50px;
        border-bottom: 1px solid #2a2e41;
        padding-bottom: 10px;
    }
    
    h3 {
        font-size: 1.5em;
        color: #7f00ff;
        margin-top: 30px;
    }
    
    p {
        font-size: 1.1em;
        color: #b0bec5;
        margin-bottom: 20px;
    }
    
    code {
        font-family: 'Fira Code', monospace;
        background-color: #1a1c29;
        color: #00e5ff;
        padding: 2px 6px;
        border-radius: 4px;
        font-size: 0.9em;
    }
    
    pre {
        background-color: #1a1c29;
        padding: 20px;
        border-radius: 8px;
        border-left: 4px solid #ff007f;
        overflow-x: auto;
    }
    
    pre code {
        background-color: transparent;
        color: #e4e4e4;
        padding: 0;
    }
    
    ul, ol {
        margin-bottom: 20px;
    }
    
    li {
        margin-bottom: 10px;
        font-size: 1.1em;
        color: #b0bec5;
    }
    
    li strong {
        color: #fff;
    }
    
    table {
        width: 100%;
        border-collapse: collapse;
        margin-top: 30px;
        margin-bottom: 30px;
        background-color: #1a1c29;
        border-radius: 8px;
        overflow: hidden;
    }
    
    th, td {
        padding: 15px;
        text-align: left;
        border-bottom: 1px solid #2a2e41;
    }
    
    th {
        background-color: #2a2e41;
        color: #00e5ff;
        font-weight: 600;
        text-transform: uppercase;
        font-size: 0.9em;
        letter-spacing: 1px;
    }
    
    td {
        color: #b0bec5;
    }
    
    .callout {
        background-color: rgba(0, 229, 255, 0.1);
        border-left: 4px solid #00e5ff;
        padding: 20px;
        margin: 30px 0;
        border-radius: 0 8px 8px 0;
    }
    
    .callout p {
        margin: 0;
        color: #00e5ff;
        font-weight: 600;
    }
    
    hr {
        border: 0;
        height: 1px;
        background-image: linear-gradient(to right, rgba(0, 229, 255, 0), rgba(0, 229, 255, 0.75), rgba(0, 229, 255, 0));
        margin: 50px 0;
    }
    """

    full_html = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="utf-8">
        <style>{css_content}</style>
    </head>
    <body>
        {html_content}
    </body>
    </html>
    """
    
    # Save temp HTML
    tmp_html = "/tmp/aria_report.html"
    with open(tmp_html, "w") as f:
        f.write(full_html)
        
    try:
        # Generate PDF using wkhtmltopdf
        options = {
            'page-size': 'A4',
            'margin-top': '0',
            'margin-right': '0',
            'margin-bottom': '0',
            'margin-left': '0',
            'encoding': "UTF-8",
            'no-outline': None,
            'enable-local-file-access': None
        }
        pdfkit.from_file(tmp_html, pdf_output, options=options)
        print(f"Stylish PDF successfully generated at: {pdf_output}")
    except Exception as e:
        print(f"Warning: pdfkit failed, falling back to creating an HTML file instead: {e}")
        from shutil import copyfile
        alt_output = pdf_output.replace(".pdf", ".html")
        copyfile(tmp_html, alt_output)
        print(f"Saved as stunning HTML file instead at: {alt_output}")

if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("Usage: make_pdf.py <input.md> <output.pdf>")
        sys.exit(1)
    render_stylish_pdf(sys.argv[1], sys.argv[2])
