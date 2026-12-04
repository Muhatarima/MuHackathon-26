import "./globals.css";

export const metadata = {
  title: "Hackathon App",
  description: "Hackathon template",
};

export default function RootLayout({ children }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
