import { hydrateRoot } from "react-dom/client";
import { App, find } from "./routes";
import "./styles.css";

hydrateRoot(document.getElementById("root")!, <App route={find(location.pathname)} />);
