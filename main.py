#!/usr/bin/env python3
import argparse
import asyncio
import sys
import os
import re
from urllib.request import Request, urlopen
from bs4 import BeautifulSoup
from playwright.async_api import async_playwright
from pypdf import PdfReader, PdfWriter

def get_filename_from_redirect(doc_id):
    """
    Hits the standard document URL to follow redirects and extract the 
    slug title from the final URL structure.
    """
    target_url = f"https://www.scribd.com/document/{doc_id}"
    print(f"[*] Checking Scribd redirect metadata for ID {doc_id}...")
    try:
        # Using a browser-like User-Agent string to ensure standard routing behavior
        req = Request(
            target_url, 
            headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'}
        )
        with urlopen(req, timeout=7) as response:
            final_url = response.geturl()
            
        # URL structure: https://www.scribd.com/document/123456789/Title-Slug-Here
        match = re.search(r"/document/\d+/(.+)$", final_url)
        if match:
            slug = match.group(1)
            # Clean up URL encoding artifacts and replace dashes with underscores
            clean_name = slug.replace("-", "_")
            # Unquote in case there are escaped characters in the URL
            from urllib.parse import unquote
            clean_name = unquote(clean_name)
            return f"{clean_name}.pdf"
            
    except Exception as e:
        print(f"[!] Warning: Could not resolve URL redirect metadata: {e}")
    
    return None

def sanitize_filename(name):
    """Removes characters that are illegal in file systems and strips whitespace."""
    name = re.sub(r'[\\/*?:"<>|]', "", name)
    name = name.strip().replace(" ", "_")
    return name if name else "compiled_document"

def remove_alternating_blank_pages(pdf_path):
    """Reads the generated PDF and extracts only the odd-numbered content pages (0-indexed: 0, 2, 4...)."""
    print("[*] Post-processing: Extracting valid pages and discarding blank breaks...")
    try:
        reader = PdfReader(pdf_path)
        writer = PdfWriter()
        
        for i in range(0, len(reader.pages), 2):
            writer.add_page(reader.pages[i])
            
        with open(pdf_path, "wb") as f:
            writer.write(f)
            
    except Exception as e:
        print(f"[-] Post-processing error: {e}", file=sys.stderr)

async def scrape_all_pages_to_pdf(doc_id, output_filename):
    url = f"https://www.scribd.com/embeds/{doc_id}/content"
    
    async with async_playwright() as p:
        print("[*] Launching headless browser...")
        browser = await p.chromium.launch(headless=True)
        page = await browser.new_page()
        
        print(f"[*] Navigating to embedding target {url}...")
        try:
            await page.goto(url, wait_until="networkidle")
        except Exception as e:
            print(f"[-] Error navigating to URL: {e}", file=sys.stderr)
            await browser.close()
            return
        
        all_pages_html = ""
        page_number = 1
        consecutive_missing = 0
        
        print("[*] Beginning sequential structural extraction...")
        while True:
            target_id = f"outer_page_{page_number}"
            locator = page.locator(f"#{target_id}")
            
            if await locator.count() > 0:
                consecutive_missing = 0 
                await locator.scroll_into_view_if_needed()
                
                is_ready = False
                for _ in range(10):  
                    classes = await locator.get_attribute("class") or ""
                    if "not_visible" not in classes and "only_ie6_border" in classes:
                        is_ready = True
                        break
                    await page.wait_for_timeout(100)
                
                page_html = await locator.evaluate("el => el.outerHTML")
                
                if is_ready:
                    print(f"[+] Page {page_number} rendered cleanly.")
                    all_pages_html += page_html
                else:
                    print(f"[!] Page {page_number} failed to load state. Injecting watermark markup...")
                    soup_patch = BeautifulSoup(page_html, 'html.parser')
                    target_div = soup_patch.find(id=target_id)
                    if target_div:
                        watermark_div = soup_patch.new_tag("div", attrs={"class": "watermark-overlay"})
                        watermark_div.string = "FAILED TO EXTRACT"
                        target_div.insert(0, watermark_div)
                        all_pages_html += str(soup_patch)
                    else:
                        all_pages_html += page_html
                
                page_number += 1
            else:
                consecutive_missing += 1
                if consecutive_missing >= 2:
                    print(f"[*] Sequence broken. Final document count: {page_number - 1} pages.")
                    break
                
                await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                await page.wait_for_timeout(1000)

        if not all_pages_html:
            print("[-] Error: No structural pages were scraped.", file=sys.stderr)
            await browser.close()
            return

        content = await page.content()
        soup = BeautifulSoup(content, 'html.parser')
        head_elements = soup.find_all(['style', 'link'])
        
        styles_html = ""
        for elem in head_elements:
            if elem.name == 'style':
                styles_html += str(elem)
            elif elem.name == 'link' and 'stylesheet' in elem.get('rel', []):
                href = elem.get('href')
                if href and not href.startswith(('http://', 'https://')):
                    base_url = "/".join(url.split("/")[:3])
                    href = f"{base_url}/{href.lstrip('/')}"
                styles_html += f'<link rel="stylesheet" href="{href}">'

        final_html = f"""
        <!DOCTYPE html>
        <html>
        <head>
            <meta charset="utf-8">
            <base href="{url}">
            {styles_html}
            <style>
                html, body {{ 
                    margin: 0 !important; 
                    padding: 0 !important; 
                    background: #fff !important;
                    -webkit-print-color-adjust: exact !important;
                }}
                .outer_page {{
                    position: relative !important;
                    margin: 0 auto !important;
                }}
                .watermark-overlay {{
                    position: absolute !important;
                    top: 0; left: 0; right: 0; bottom: 0;
                    background: rgba(255, 0, 0, 0.12) !important;
                    color: rgba(200, 0, 0, 0.6) !important;
                    font-size: 52px !important;
                    font-weight: bold !important;
                    font-family: sans-serif !important;
                    display: flex !important;
                    align-items: center !important;
                    justify-content: center !important;
                    text-transform: uppercase !important;
                    letter-spacing: 2px !important;
                    z-index: 99999 !important;
                    pointer-events: none !important;
                    border: 5px dashed rgba(200, 0, 0, 0.4) !important;
                    box-sizing: border-box !important;
                }}
            </style>
        </head>
        <body>
            {all_pages_html}
        </body>
        </html>
        """
        
        print("[*] Generating final print asset output layout...")
        await page.set_content(final_html, wait_until="networkidle")
        
        print(f"[*] Compiling raw PDF: {output_filename}...")
        await page.pdf(
            path=output_filename,
            format="A4",
            print_background=True,
            margin={"top": "0px", "bottom": "0px", "left": "0px", "right": "0px"} 
        )
        await browser.close()
        
        remove_alternating_blank_pages(output_filename)
        print(f"[+] Process finished successfully! Output saved to: {output_filename}")

def main():
    parser = argparse.ArgumentParser(
        description="Targeted Scribd page extractor optimized with clean post-processing page filtering."
    )
    parser.add_argument("id", help="Scribd document ID or full URL location string")
    parser.add_argument("-o", "--output", default=None, help="Output file designation (defaults to slug title if omitted)")
    
    args = parser.parse_args()
    doc_id = "".join(filter(str.isdigit, args.id))
    if not doc_id:
        print("[-] Error: Could not determine valid numerical identifier from input parameters.", file=sys.stderr)
        sys.exit(1)

    # Resolve filename immediately if not explicitly provided via flags
    if args.output is None:
        resolved_filename = get_filename_from_redirect(doc_id)
        if resolved_filename:
            output_filename = sanitize_filename(resolved_filename)
            # Ensure it ends with .pdf after sanitizing
            if not output_filename.lower().endswith(".pdf"):
                output_filename += ".pdf"
        else:
            print("[!] Fallback: Could not parse redirect string. Reverting to fallback name.")
            output_filename = "compiled_document.pdf"
    else:
        output_filename = args.output

    asyncio.run(scrape_all_pages_to_pdf(doc_id, output_filename))

if __name__ == "__main__":
    main()